"""Pure proposal entry point. Inputs contain only the current draft and image-space views."""
import base64
import operator
from time import perf_counter

import numpy as np
from scipy import ndimage as ndi

from .graph_cut import BAND_MM, solve_roi
from .knowledge import build_priors, retrieve
from .vision import review_vision


def _mask(value, shape, default=False):
    if value is None:
        return np.full(shape,default,dtype=bool)
    array = np.asarray(value)
    if array.shape != shape or array.dtype.kind not in "bui" or not np.all((array==0) | (array==1)):
        raise ValueError("掩膜须与显示网格一致并使用二值编码")
    return array.astype(bool,copy=False)


def _box(value,shape):
    if len(value) != 4:
        raise ValueError("框需要四个整数坐标")
    try:
        x,y,u,v = map(operator.index,value)
    except TypeError as exc:
        raise ValueError("框坐标须为整数") from exc
    if not (0 <= x < u <= shape[1] and 0 <= y < v <= shape[0]):
        raise ValueError("框超出原图切面或为空")
    return x,y,u,v


def _neighbors(frames,shape,label):
    output = []
    used = set()
    for n in frames:
        offset = n["offset"]
        if offset not in (-1,1) or offset in used:
            raise ValueError("邻片须为同切面前后各一片")
        used.add(offset)
        image = np.asarray(n["image"])
        if image.shape != shape:
            raise ValueError("邻片与本片的网格不匹配")
        if "target_mask" in n:
            mask = _mask(n["target_mask"],shape)
        elif n.get("labels") is not None:
            labels = np.asarray(n["labels"])
            if labels.shape != shape or labels.dtype.kind not in "bui":
                raise ValueError("邻片类别网格不匹配")
            mask = labels == label
        else:
            mask = np.zeros(shape,bool)
        has_labels = n.get("target_mask") is not None or n.get("labels") is not None
        valid = _mask(n.get("valid_mask"),shape,has_labels) & np.isfinite(image) & has_labels
        output.append(dict(image=image,mask=mask,valid=valid,offset=int(offset)))
    return output


def _delta_mask(delta,key,shape):
    value = delta.get(key)
    if not isinstance(value,str):
        return _mask(value,shape)
    x,y,u,v = _box(delta.get("bbox",[0,0,shape[1],shape[0]]),shape)
    try:
        data = base64.b64decode(value,validate=True)
        patch = np.frombuffer(data,np.uint8).reshape(v-y,u-x)
    except (ValueError,TypeError) as exc:
        raise ValueError("来源修改的掩膜编码或尺寸无效") from exc
    full = np.zeros(shape,bool)
    full[y:v,x:u] = _mask(patch,(v-y,u-x))
    return full


def _encode(mask):
    return base64.b64encode(np.asarray(mask,np.uint8).tobytes()).decode("ascii")


def _regions(out, result, old, crop, priors, neighbors, spacing, entries):
    new,conflict = result["candidate"], result["conflict"]
    added,removed = new & ~old, old & ~new
    components, _ = ndi.label(added | removed | conflict,np.ones((3,3)))
    old_edge = old & ~ndi.binary_erosion(old)
    new_edge = new & ~ndi.binary_erosion(new)
    to_old = ndi.distance_transform_edt(~old_edge,sampling=spacing) if old_edge.any() else None
    to_new = ndi.distance_transform_edt(~new_edge,sampling=spacing) if new_edge.any() else None
    changed_by_prior = result["with_prior"] != result["without_prior"]
    sources = [entry["source_id"] for entry in entries]
    has_protocol = any(entry["kind"] == "protocol" for entry in entries)
    for idx,patch in enumerate(ndi.find_objects(components),1):
        if patch is None:
            continue
        member = components[patch] == idx
        add,rem,blocked = [field[patch] & member for field in (added,removed,conflict)]
        # Energy terms apply to selecting this region alone, holding the rest fixed.
        select = np.zeros(old.shape,bool)
        select[patch] = member
        energy = result["energy"].delta(select,new)
        cnt_add,cnt_rem,cnt_block = (int(field.sum()) for field in (add,rem,blocked))
        action = ("reshape" if cnt_add and cnt_rem else "add" if cnt_add else "remove" if cnt_rem else "conflict")
        rid = "r"+str(idx)
        bounds = [int(crop[1].start+patch[1].start),int(crop[0].start+patch[0].start),
                  int(crop[1].start+patch[1].stop),int(crop[0].start+patch[0].stop)]
        shifts = []
        if to_old is not None:
            shifts.extend(to_old[patch][member & new_edge[patch]].tolist())
        if to_new is not None:
            shifts.extend(to_new[patch][member & old_edge[patch]].tolist())
        prior_ids = [k for k,value in priors["fields"].items() if priors["enabled"] and (value[patch]&member).any()]
        support = samples = 0
        for n in neighbors:
            known = n["valid"][crop][patch] & (add | rem)
            correct = n["mask"][crop][patch] == new[patch]
            support += int(np.count_nonzero(known & correct))
            samples += int(known.sum())
        with_prior_pixels = int(np.count_nonzero(changed_by_prior[patch] & member))
        evidence_id = "cut-"+rid
        evid = dict(evidence_id=evidence_id,region_id=rid,bbox=bounds,
                    foreground_median=result["foreground_median"],background_median=result["background_median"],
                    added_pixels=cnt_add,removed_pixels=cnt_rem,protected_pixels=cnt_block,
                    energy_delta=energy,neighbor_support_pixels=support,neighbor_measured_pixels=samples,
                    with_without_prior_pixels=with_prior_pixels)
        out["evidence"].append(evid)
        reason = (f"框内新增 {cnt_add}、移除 {cnt_rem} 像素。"
                  f"外观代价变化 {energy['appearance']:+.2f}，边界代价变化 {energy['boundary']:+.2f}。")
        counter = []
        if cnt_block:
            counter.append(f"{cnt_block} 个位置受其他类别保护。")
        if samples:
            counter.append(f"邻片可比位置中 {support}/{samples} 支持此修改。")
        if not has_protocol:
            counter.append("缺少与当前类别及模态匹配的标注条目。")
        reason += "".join(counter)
        reason += f"开关空间先验后，本区域有 {with_prior_pixels} 个像素不同。" if with_prior_pixels else "本区域先验开关结果一致。"
        out["regions"].append(dict(region_id=rid,bbox=bounds,action=action,add_mask=_encode(add),remove_mask=_encode(rem),
                                   conflict_mask=_encode(blocked),status="needs_review" if (
                                       cnt_block or not has_protocol or (samples and support*2<samples)
                                       or energy["appearance"] >= 0) else "suggested",
                                   reason=reason,source_ids=sources,evidence_ids=[evidence_id],prior_ids=prior_ids,
                                   energy_delta=energy,boundary_shift_mm=round(max(shifts),3) if shifts else None,
                                   boundary_shift_metric="maximum local changed-boundary distance",
                                   with_without_prior_changed=bool(with_prior_pixels),added_pixels=cnt_add,
                                   removed_pixels=cnt_rem,conflict_pixels=cnt_block,counterevidence=counter))


def propose(context: dict, images: dict, knowledge=None, provider=None) -> dict:
    """Return review candidates without external access unless vision and consent are explicit.

    Image and label inputs are displayed (row,column) planes. The requested ROI
    uses original half-open (x,y) coordinates. Optional target_mask indicates a
    selected channel for overlapping labels. Neighbour valid_mask excludes unsaved
    or unprocessed labels. All knowledge is retrieved from the local catalog.
    """
    started = perf_counter()
    image = np.asarray(images["image"])
    labels = np.asarray(images["labels"])
    if image.ndim != 2 or image.shape != labels.shape or labels.dtype.kind not in "bui":
        raise ValueError("影像和整数类别图须位于相同的二维显示网格")
    label = operator.index(context["label_value"])
    if label <= 0 or context["intent"] not in ("add","remove","reshape"):
        raise ValueError("请指定有效类别和补、删或修边操作")
    if context.get("mode","local") not in ("local","vision"):
        raise ValueError("未知复核模式")
    x,y,u,v = _box(context["box"],image.shape)
    spacing = np.asarray(images["spacing"],float)
    if spacing.shape != (2,) or not np.isfinite(spacing).all() or spacing.min() <= 0:
        raise ValueError("缺少有效的毫米像素间距")
    old = _mask(images["target_mask"],image.shape) if "target_mask" in images else labels == label
    overlap = (context.get("label_protocol")=="overlap" or context.get("label_mode")=="overlap"
               or context.get("protocol")=="overlap")
    protected = _mask(images.get("protected_mask"),image.shape)
    if not overlap:
        protected = protected | ((labels!=0) & ~old)
    # The optimisation includes a fixed halo, to model edges crossing ROI boundaries.
    py,px = np.maximum(2,np.ceil(12.0/spacing)).astype(int)
    crop = np.s_[max(0,y-py):min(image.shape[0],v+py),max(0,x-px):min(image.shape[1],u+px)]
    img,base = image[crop],old[crop]
    area = np.s_[y-crop[0].start:v-crop[0].start,x-crop[1].start:u-crop[1].start]
    editable = np.zeros(img.shape,bool)
    editable[area] = True
    neighbors = _neighbors(images.get("neighbors",[]),image.shape,label)
    seeds = {"editable":editable,"protected":protected[crop]}
    for src,dst,default in (("valid_mask","valid",True),("label_coverage","label_coverage",True),("locked_mask","locked",False),
                            ("foreground_seeds","foreground",False),("background_seeds","background",False)):
        seeds[dst] = _mask(images.get(src),image.shape,default)[crop]
    delta = context.get("source_delta")
    receipt = {"tool":"graph_cut","solver":"scipy.sparse.csgraph.maximum_flow","status":"abstained",
               "prior_comparison":"not_run","reshape_band_mm":BAND_MM}
    task = context.get("task") or {}
    fields = ("task_id", "label_value", "intent", "modality", "protocol_version", "knowledge_enabled",
              "use_priors", "priors_enabled", "task_rules_enabled", "orientation_verified", "verified_bilateral_localization")
    task_context = {key: context.get(key, task.get(key)) for key in fields if key in context or key in task}
    entries = retrieve(task_context,knowledge)
    priors = build_priors(task_context,entries,neighbors,images,crop,img.shape,spacing)
    out = dict(status="abstained",reason="",run_mode="local",mode="local",requested_mode=context.get("mode","local"),
               regions=[],evidence=[],citations=entries,views_used=["current_image","saved_label"]+[
                   f"neighbor_{n['offset']:+d}" for n in neighbors],
               tool_receipts=[receipt,{"tool":"knowledge_retrieval","status":"succeeded",
                              "source_ids":[r["source_id"] for r in entries],"relations":priors["reports"]}],
               source_edit_id=context.get("source_edit_id") or (delta or {}).get("source_edit_id"),
               unchanged_available=True)
    if delta is not None:
        for key in ("add","remove"):
            hint = _delta_mask(delta,key+"_mask",image.shape)[crop]
            seeds[key+"_hint"] = ndi.distance_transform_edt(~hint,sampling=spacing)<=2.0 if hint.any() else hint
        if not base.any() and seeds["add_hint"].any():
            samples = [n["image"][crop][n["mask"][crop]&n["valid"][crop]&seeds["add_hint"]] for n in neighbors]
            if samples:
                seeds["neighbor_fg_samples"] = np.concatenate(samples)
            bg_samples = []
            for n in neighbors:
                target = n['mask'][crop]
                if target.any():
                    outside = ndi.distance_transform_edt(~target,sampling=spacing) >= 3.0
                    bg_samples.append(n['image'][crop][outside & n['valid'][crop]])
            if bg_samples:
                seeds['neighbor_bg_samples'] = np.concatenate(bg_samples)
    if context.get("source_edit_id") and delta is None:
        result = {"reason":"缺少相邻片已保存的修改，无法定位传播位置。"}
    else:
        result = solve_roi(img,base,context["intent"],priors,seeds,spacing)
    if "reason" in result:
        out["reason"] = result["reason"]
    else:
        _regions(out,result,base,crop,priors,neighbors,spacing,entries)
        comparison = result["with_prior"] != result["without_prior"]
        different = int(np.count_nonzero(comparison))
        if different:
            ys, xs = np.where(comparison)
            sy, sx = slice(ys.min(),ys.max()+1), slice(xs.min(),xs.max()+1)
            receipt["prior_comparison_patch"] = {
                "bbox":[int(crop[1].start+sx.start),int(crop[0].start+sy.start),
                        int(crop[1].start+sx.stop),int(crop[0].start+sy.stop)],
                "changed_mask":_encode(comparison[sy,sx])}
        receipt.update(status="succeeded",prior_comparison="solved_twice" if priors["active"] else "identical_objectives",
                       prior_enabled=priors["enabled"],prior_ids=list(priors["fields"]),with_without_prior_pixels=different,
                       foreground_samples=result["foreground_samples"],background_samples=result["background_samples"],
                       foreground_source=result['foreground_source'],background_source=result['background_source'],
                       with_prior_changed_pixels=int(np.count_nonzero(result["with_prior"] != base)),
                       without_prior_changed_pixels=int(np.count_nonzero(result["without_prior"] != base)))
        actionable = any(r["added_pixels"] or r["removed_pixels"] for r in out["regions"])
        out["status"] = "suggested" if actionable else "needs_review" if out["regions"] else "abstained"
        out["reason"] = ("可逐处查看并接受修改。" if actionable else
                         "这些位置受类别保护，须人工复核。" if out["regions"] else "当前框内没有获得支持的修改，建议保留原样。")
    receipt["elapsed_ms"] = round(1000*(perf_counter()-started),1)
    review_vision(out,context,image,old,neighbors,provider)
    return out
