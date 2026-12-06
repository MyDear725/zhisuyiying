"""Local OASIS/Bi-JROS cortical ribbon review. Inputs are MRI and predictions only."""
import json
from functools import lru_cache

import numpy as np
from scipy.ndimage import distance_transform_edt, label as connected_components, maximum_filter

from . import bi_jros, services as svc
from .imaging import MaskFormatError, decode_mask, encode_mask, extract_slice, in_plane_spacing, n_slices
from .store import resolve_case_path


def local_evidence(image, labels, neighbors, additions, exclude_mask=None, max_margin=8):
    candidate = additions.astype(bool) & (labels == 0)
    total = int(candidate.sum())
    adjacent = np.zeros_like(candidate)
    for neighbor in neighbors:
        adjacent |= maximum_filter(neighbor == 22, size=3, mode="constant")
    evidence = {"proposed": total, "protocol": "oasis_cortex_t1_v1"}
    if not total:
        return candidate, None, adjacent, evidence | {"reason": "粗框没有可新增的背景像素。"}
    y, x = np.where(candidate)
    excluded = candidate if exclude_mask is None else exclude_mask
    for margin in (8, 16, 32):
        if margin > max_margin:
            break
        roi = np.s_[max(0, y.min()-margin):y.max()+margin+1, max(0, x.min()-margin):x.max()+margin+1]
        patch, tissue = image[roi], labels[roi]
        samples = [patch[(tissue == value) & np.isfinite(patch) & (patch > 0) & ~excluded[roi]]
                   for value in (0, 22, 11)]
        if all(len(sample) >= 8 for sample in samples):
            break
    else:
        samples = []
    if not samples or any(len(sample) < 8 for sample in samples):
        return candidate, None, adjacent, evidence | {"reason": "局部可用的组织样本不足，请人工查看粗框。"}
    medians = [float(np.median(sample)) for sample in samples]
    dark, gray, white = medians
    evidence["local_medians"] = {"unassigned": dark, "cortex": gray, "white_matter": white}
    if not dark < gray < white or not neighbors:
        return candidate, None, adjacent, evidence | {"reason": "局部 T1 灰度层次或相邻片依据不足，留待人工检查。"}
    intensity = (image >= (dark+gray)/2) & (image <= (gray+white)/2)
    return candidate, intensity, adjacent, evidence | {"reason": "按局部 T1 灰度与相邻片皮层位置筛选。", "neighbor_count": len(neighbors),
                             "outside_intensity": int((candidate & ~intensity).sum()),
                             "without_adjacent_support_after_intensity": int((candidate & intensity & ~adjacent).sum())}


def filter_additions(image, labels, neighbors, additions):
    candidate, intensity, adjacent, info = local_evidence(image, labels, neighbors, additions)
    return candidate & adjacent & (intensity if intensity is not None else False), info


def check_preview(image, current, neighbors, proposed):
    """Check each connected edit against its own local evidence."""
    base = current == 22
    proposed = proposed.astype(bool)
    added, removed = proposed & ~base & (current == 0), base & ~proposed
    changed = added | removed
    tissue = current.copy()
    tissue[changed] = 0
    flags = np.zeros_like(changed)
    regions = []
    unavailable = 0
    for operation, edits in (("add", added), ("remove", removed)):
        parts, count = connected_components(edits, structure=np.ones((3, 3), dtype=bool))
        for component in range(1, count + 1):
            area = parts == component
            pixels = np.flatnonzero(area)
            _, intensity, adjacent, info = local_evidence(image, tissue, neighbors, area, changed, 32)
            ys, xs = np.where(area)
            region = {"operation": operation, "pixels": pixels.tolist(), "size": len(pixels),
                      "box": [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1],
                      "neighbor_count": len(neighbors), "neighbor_supported": int((area & adjacent).sum()),
                      "available": intensity is not None, "reason": info["reason"]}
            if intensity is None:
                unavailable += 1
                region.update({"flagged_pixels": [], "flagged": 0})
            else:
                support = intensity & adjacent
                flagged = area & (~support if operation == "add" else support)
                flags |= flagged
                medians = info["local_medians"]
                region.update({"flagged_pixels": np.flatnonzero(flagged).tolist(), "flagged": int(flagged.sum()),
                               "intensity_supported": int((area & intensity).sum()),
                               "median_intensity": float(np.median(image[area])),
                               "gray_min": (medians["unassigned"] + medians["cortex"]) / 2,
                               "gray_max": (medians["cortex"] + medians["white_matter"]) / 2})
            regions.append(region)
    regions.sort(key=lambda region: (-region["flagged"], -region["size"], region["box"][1], region["box"][0]))
    available = any(region["available"] for region in regions)
    return flags, {"available": available,
                   "reason": "逐处检查局部 T1 灰度范围与相邻切片标签位置。" if available else "局部可用组织样本或相邻片依据不足。",
                   "added": int(added.sum()), "removed": int(removed.sum()),
                   "flagged_added": int((flags & added).sum()), "flagged_removed": int((flags & removed).sum()),
                   "unavailable_regions": unavailable, "regions": regions}


def knowledge_preview(conn, lv_id, index, body):
    lv = context(conn, lv_id)
    if lv["source"] != "auto_candidate" or lv["review_status"] != "pending" or body.label_value != 22:
        raise svc.ServiceError(409, "请打开可编辑的 OASIS 标签 22。")
    raw, _ = bi_jros.raw_output(conn, lv_id)
    plane = lv["plane"]
    if not 0 <= index < n_slices(raw.shape, plane):
        raise svc.ServiceError(422, "切片位置超出范围。")
    def frame(i):
        original = extract_slice(raw, plane, i)
        row = conn.execute("SELECT labels,revision FROM multiclass_edits WHERE label_version_id=? AND slice_index=?",
                           (lv_id, i)).fetchone()
        return (np.frombuffer(row["labels"], np.uint8).reshape(original.shape), row["revision"]) if row else (original, 0)
    current, revision = frame(index)
    if body.revision != revision:
        raise svc.ServiceError(409, "切片已更新，请重新打开。")
    if (body.height, body.width) != current.shape:
        raise svc.ServiceError(422, "掩膜尺寸不一致。")
    try:
        proposed = decode_mask(body.mask, *current.shape)
    except MaskFormatError as exc:
        raise svc.ServiceError(422, str(exc)) from exc
    with np.load(resolve_case_path(lv["case_id"]), allow_pickle=False) as data:
        image = extract_slice(data["image"], plane, index)
    neighbors = [frame(i)[0] for i in (index-1, index+1) if 0 <= i < n_slices(raw.shape, plane)]
    flags, result = check_preview(image, current, neighbors, proposed)
    return result | {"flag_mask": encode_mask(flags), "revision": revision,
                     "source": "https://surfer.nmr.mgh.harvard.edu/fswiki/FsTutorial/OutputData_tktools",
                     "method": "cortex_intensity_neighbor_v1"}


def file_version(path):
    stat = path.stat()
    return path, stat.st_mtime_ns, stat.st_size


@lru_cache(maxsize=4)
def registered_cortex(target_version, reference_version, model_versions):
    # The labelled support and MRI-only target cross the inference boundary separately.
    with np.load(target_version[0], allow_pickle=False) as target, np.load(reference_version[0], allow_pickle=False) as ref:
        if "label" not in ref:
            raise ValueError("参考病例缺少配对标签")
        image, support, labels = target["image"], ref["image"], ref["label"]
        target_grid = json.loads(str(target["meta"]))["canonical_affine"]
        support_grid = json.loads(str(ref["meta"]))["canonical_affine"]
        if (labels.shape != support.shape or image.shape != support.shape or not np.allclose(target_grid, support_grid)
                or 22 not in labels or not np.isin(np.unique(labels), bi_jros.LABELS).all()):
            raise ValueError("参考病例的空间网格或标签不匹配")
        if np.array_equal(image, support):
            raise ValueError("目标与参考为同一影像")
        warped, _ = bi_jros.predict(image, support=(support, labels))
    return warped == 22


def reference_slice(conn, case_id, plane, index):
    paths = bi_jros.paths()
    rows = conn.execute("SELECT case_id FROM cases WHERE dataset_id='oasis_local' AND split='reference' ORDER BY case_id")
    def subject(key):
        return key.split("_MR", 1)[0]
    ref_id = next((r[0] for r in rows if subject(r[0]) != subject(case_id)), None)
    if not ref_id:
        return None, {"available": False, "reason": "参考库中没有可用于这个病例的独立标注样例。"}
    try:
        versions = tuple(file_version(p) for p in (paths[2], paths[1]/"models.py", paths[1]/"layers.py"))
        registered = registered_cortex(file_version(resolve_case_path(case_id)),
                                      file_version(resolve_case_path(ref_id)), versions)
    except (OSError, KeyError, ValueError, svc.ServiceError) as exc:
        reason = exc.message if isinstance(exc, svc.ServiceError) and exc.status == 409 else "参考影像、标签或配准模型暂不可用"
        return None, {"available": False, "case_id": ref_id, "reason": reason}
    return extract_slice(registered, plane, index), {"available": True, "case_id": ref_id}


def compare_evidence(image, current, neighbors, added, atlas, source, *, strong_disputes=False):
    candidate, intensity, adjacent, info = local_evidence(image, current, neighbors, added)
    local = candidate & adjacent & (intensity if intensity is not None else False)
    response = info | {"mask": encode_mask(local), "kept": int(local.sum()),
                       "withdrawn": int(candidate.sum() - local.sum()), "reference": source,
                       "intensity_available": intensity is not None, "regions": []}
    if atlas is None:
        return response | {"agreement_mask": encode_mask(local), "agreed": int(local.sum())}
    # Record the three votes separately. A conflict is never silently written to the preview.
    votes = adjacent.astype(np.uint8)*2 + atlas.astype(np.uint8)*4
    if intensity is not None:
        votes += intensity.astype(np.uint8)
    agreed = candidate & (votes == 7)
    groups = []
    weak = np.zeros_like(candidate)
    for code in range(0 if intensity is None else 1, 7):
        if strong_disputes and intensity is not None and code in (1, 2, 4):
            weak |= candidate & (votes == code)
            continue
        indexed, count = connected_components(candidate & (votes == code), np.ones((3, 3), dtype=bool))
        if count:
            indices = np.flatnonzero(indexed)
            order = indices[np.argsort(indexed.flat[indices], kind="stable")]
            for pixels in np.split(order, np.flatnonzero(np.diff(indexed.flat[order]))+1):
                groups.append({"votes": code, "pixels": pixels.tolist()})
    groups.sort(key=lambda g: (-len(g["pixels"]), g["pixels"][0]))
    return response | {"agreement_mask": encode_mask(agreed), "agreed": int(agreed.sum()), "regions": groups,
                       "weak_mask": encode_mask(weak), "weak": int(weak.sum())}


def inspect_box(image, current, neighbors, box, spacing, atlas, source):
    h, w = current.shape
    if len(box) != 4 or not np.isfinite(box).all() or not (0 <= box[0] < box[2] <= w and 0 <= box[1] < box[3] <= h):
        raise svc.ServiceError(422, "请在本片范围内框选有效区域。")
    x0, y0, x1, y1 = np.ceil(box).astype(int)
    roi = np.zeros_like(current, dtype=bool)
    roi[y0:y1,x0:x1] = True
    cortex = current == 22
    near = distance_transform_edt(~cortex, sampling=spacing) <= 3.0 if cortex.any() else cortex
    # A detached island is eligible when the registered atlas and a neighbor both point to it.
    if atlas is not None:
        for neighbor in neighbors:
            near |= atlas & maximum_filter(neighbor == 22, size=3, mode="constant")
    candidate = roi & near & (current == 0)
    result = compare_evidence(image, current, neighbors, candidate, atlas, source, strong_disputes=True)
    return result | {"method": "single_reference_cortex_box_v1", "protected": int((roi & (current != 0) & ~cortex).sum())}


def context(conn, lv_id):
    lv = svc.get_label_version(conn, lv_id)
    dataset = conn.execute("SELECT dataset_id FROM cases WHERE case_id=?", (lv["case_id"],)).fetchone()
    if not dataset or dataset[0] != "oasis_local" or lv["method"] != "bi_jros_seg_decoder_v1":
        raise svc.ServiceError(409, "此复核规则仅适用于本地 OASIS 的 Bi-JROS 皮层补标。")
    return lv


def box_history(conn, lv_id, index):
    lv = context(conn, lv_id)
    rows = conn.execute("""SELECT i.id,i.metadata_json,i.created_at FROM model_inferences i
                           JOIN label_versions v ON v.id=i.label_version_id
                           WHERE v.case_id=? AND v.plane=? AND v.method=? AND i.slice_index=? ORDER BY i.id""",
                        (lv["case_id"], lv["plane"], lv["method"], index))
    boxes, seen = [], set()
    for row in rows:
        meta = json.loads(row["metadata_json"])
        if (meta.get("method") in ("medsam_box_v1", "single_reference_cortex_box_v1") and meta.get("label_value") in (None, 22)
                and meta.get("operation") in (None, "add") and meta.get("box")):
            key = tuple(meta["box"])
            if key not in seen:
                boxes.append({"id": row["id"], "box": key, "created_at": row["created_at"],
                              "legacy": meta.get("label_value") is None})
                seen.add(key)
    return {"boxes": boxes[::-1]}


def review(conn, lv_id, index, body, *, box_prompt=False):
    lv = context(conn, lv_id)
    raw, _ = bi_jros.raw_output(conn, lv_id)
    plane = lv["plane"]
    count = n_slices(raw.shape, plane)
    if not 0 <= index < count or body.label_value != 22:
        raise svc.ServiceError(422, "请选择标签 22 和有效的切片。")
    current = extract_slice(raw, plane, index)
    row = conn.execute("SELECT labels,revision FROM multiclass_edits WHERE label_version_id=? AND slice_index=?",
                       (lv_id, index)).fetchone()
    if body.revision != (row["revision"] if row else 0):
        raise svc.ServiceError(409, "切片已更新，请重新打开本片后复核。")
    if row:
        current = np.frombuffer(row["labels"], np.uint8).reshape(current.shape)
    if (body.height, body.width) != current.shape:
        raise svc.ServiceError(422, "补标掩膜尺寸不一致。")
    if not box_prompt:
        try:
            added = decode_mask(body.mask, *current.shape)
        except MaskFormatError as exc:
            raise svc.ServiceError(422, str(exc)) from exc
    with np.load(resolve_case_path(lv["case_id"]), allow_pickle=False) as data:
        image = extract_slice(data["image"], plane, index)
        spacing = in_plane_spacing(json.loads(str(data["meta"]))["spacing_mm"], plane)
    neighbors = []
    for i in (index-1, index+1):
        if 0 <= i < count:
            saved = conn.execute("SELECT labels FROM multiclass_edits WHERE label_version_id=? AND slice_index=?",
                                 (lv_id, i)).fetchone()
            neighbors.append(np.frombuffer(saved[0], np.uint8).reshape(current.shape) if saved else extract_slice(raw, plane, i))
    atlas, source = reference_slice(conn, lv["case_id"], plane, index)
    if box_prompt:
        result = inspect_box(image, current, neighbors, body.box, spacing, atlas, source)
        from . import db
        metadata = {"method": result["method"], "label_value": 22, "operation": "add", "box": body.box,
                    "reference": source, "agreed": result["agreed"], "conflict_regions": len(result["regions"])}
        with db.transaction(conn):
            conn.execute("INSERT INTO model_inferences(label_version_id,slice_index,metadata_json,created_at) VALUES (?,?,?,?)",
                         (lv_id, index, json.dumps(metadata), db.now_iso()))
        return result
    return compare_evidence(image, current, neighbors, added, atlas, source)
