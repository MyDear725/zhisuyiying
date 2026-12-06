"""Seed-connected 4-neighbour growth, with explicit class-specific ROI coverage."""
from numbers import Integral
from time import perf_counter

import numpy as np
from scipy import ndimage

from ..imaging import PLANES, extract_slice, insert_slice, n_slices
from ..services import ServiceError


def _int(value):
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise ServiceError(422, "需要整数像素坐标、片号和标签")
    return int(value)


def _points(region, key, fallback, box):
    points = region.get(key)
    if points is None or points == []:
        points = fallback
    if not isinstance(points, (tuple,list)) or len(points) > 4096:
        raise ServiceError(422, "种子数量无效")
    result = []
    for pair in points:
        if not isinstance(pair, (tuple,list)) or len(pair) != 2:
            raise ServiceError(422, "种子格式为 [x,y]")
        x,y = map(_int, pair)
        if not (box[0] <= x < box[2] and box[1] <= y < box[3]):
            raise ServiceError(422, "种子超出选框")
        result.append((x,y))
    return sorted(set(result))


def _grow(image, region):
    box = region.get("box")
    if not isinstance(box,(tuple,list)) or len(box) != 4:
        raise ServiceError(422,"需要半开矩形 box=[x0,y0,x1,y1]")
    x0,y0,x1,y1 = box = list(map(_int,box))
    h,w = image.shape
    if not (0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h):
        raise ServiceError(422, "选框超出切面或为空")
    roi = image[y0:y1,x0:x1]
    center = ((x0+x1-1)//2,(y0+y1-1)//2)
    fg = _points(region,"foreground_points",[center],box)
    corners = {(x0,y0),(x0,y1-1),(x1-1,y0),(x1-1,y1-1)}
    bg = _points(region,"background_points",sorted(corners-set(fg)),box)
    if set(fg) & set(bg):
        raise ServiceError(422,"前景和背景种子重合")
    seed_mask = np.zeros(roi.shape,dtype=bool)
    for x,y in fg:
        seed_mask[y-y0,x-x0] = True
    f = np.median([image[y,x] for x,y in fg])
    foreground_cost = np.abs(roi.astype(np.float64)-f)
    # Intensity ties alone cannot extend the seed into a homogeneous ROI.
    b = float(np.median([image[y,x] for x,y in bg])) if bg else float(f)
    eligible = foreground_cost < np.abs(roi.astype(np.float64)-b)
    eligible |= seed_mask
    for x,y in bg:
        eligible[y-y0,x-x0] = False
    connected = ndimage.binary_propagation(seed_mask, mask=eligible)
    # Conflicting classes compete by standardized appearance, then distance from the prompt.
    dist = ndimage.distance_transform_edt(~seed_mask)
    cost = foreground_cost / max(float(abs(f-b)),1e-8) + dist / max(roi.shape)
    cost[seed_mask] = -1.0
    seeds = {"foreground_points":[list(p) for p in fg],"background_points":[list(p) for p in bg],
             "seed_source":{"foreground":"user" if region.get("foreground_points") else "box_center",
                            "background":"user" if region.get("background_points") else "box_corners"},
             "foreground_median":float(f),"background_median":b}
    return box,connected,cost,seeds


def segment(image, task, prompt):
    started = perf_counter()
    plane = prompt.get("plane",task.get("plane","axial"))
    if plane not in PLANES:
        raise ServiceError(422,"未知切面")
    index = _int(prompt.get("slice_index"))
    if not 0 <= index < n_slices(image.shape,plane):
        raise ServiceError(422,"片号超出原图范围")
    regions = prompt.get("regions",[prompt])
    if not isinstance(regions,list) or not 1 <= len(regions) <= 64:
        raise ServiceError(422,"请提供 1 至 64 个目标选框")
    img = extract_slice(image,plane,index)
    ids = {int(i) for i in task["labels"]} - {0}
    dtype = np.min_scalar_type(max(ids))
    output = np.zeros(img.shape,dtype=dtype)
    best = np.full(img.shape,np.inf)
    conflicts = np.zeros(img.shape,dtype=bool)
    hard = {}
    seeds,scope = [],[]
    channels = {}
    for region in regions:
        if not isinstance(region,dict):
            raise ServiceError(422,"目标选框无效")
        value = _int(region.get("label_value"))
        if value not in ids:
            raise ServiceError(422,"当前任务未定义所选类别")
        box, mask, cost, sample = _grow(img,region)
        x0,y0,x1,y1 = box
        roi = np.s_[y0:y1,x0:x1]
        if task.get("protocol") == "overlap":
            ch = channels.setdefault(str(value),np.zeros(img.shape,dtype=np.uint8))
            ch[roi] |= mask
        else:
            for p in sample["foreground_points"]:
                if hard.setdefault(tuple(p),value) != value:
                    raise ServiceError(422,"互斥类别共享前景种子")
            current = output[roi]
            conflicts[roi] |= mask & (current != 0) & (current != value)
            update = mask & ((cost < best[roi]) | ((cost == best[roi]) & (value < current)))
            current[update] = value
            best[roi][update] = cost[update]
        seeds.append({"label_value":value,"box":box,**sample})
        scope.append({"slice_index":index,"label_value":value,"box":box})
    def to_volume(sl):
        vol = np.zeros(image.shape,dtype=sl.dtype)
        insert_slice(vol,plane,index,sl)
        return vol
    volume = {v:to_volume(sl) for v,sl in channels.items()} if channels else to_volume(output)
    return {"volume":volume,"coverage":{"scope":"roi","plane":plane,"slice_indices":[index],
            "target_ids":sorted({r["label_value"] for r in scope}),"regions":scope},
            "metadata":{"seeds":seeds,"connectivity":4,"conflict_pixels":int(conflicts.sum()),
                        "space":"canonical RAS display slice","interpolation":"none","run_mode":"fresh",
                        "elapsed_seconds":perf_counter()-started}}

