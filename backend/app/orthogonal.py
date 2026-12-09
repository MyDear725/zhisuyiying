"""Read-only orthogonal views for exercises, released scores and legacy annotation versions."""
from __future__ import annotations

import numpy as np

from . import services as svc
from .imaging import PLANES, encode_labels, extract_slice, insert_slice, n_slices, normalize_intensity, unpack_blob
from .store import load_case


def image_frame(case, plane, index):
    total = n_slices(case.image.shape, plane)
    index = total // 2 if index is None else index
    if not 0 <= index < total:
        raise svc.ServiceError(422, "切片超出此切面的范围")
    gray = normalize_intensity(case.image_slice(plane, index), case.meta["p_low"], case.meta["p_high"])
    return {"case_id": case.case_id, "slice_index": index, "total": total,
            "height": gray.shape[0], "width": gray.shape[1], "gray": encode_labels(np.rint(255 * gray)),
            "spacing": case.spacing2d(plane), "orientation": case.orientation(plane)}


def sparse_frame(shape, source_plane, slices, plane, index):
    """Project only recorded pixels onto the requested plane, using a one-voxel slab."""
    target_axis = PLANES[plane].fixed_axis
    slab_shape = list(shape)
    slab_shape[target_axis] = 1
    slab = np.zeros(slab_shape, dtype=np.uint8)
    spec = PLANES[source_plane]
    for source_index, pixels in slices:
        if source_plane == plane:
            if source_index == index:
                return pixels
            continue
        if target_axis == spec.row_axis:
            row = shape[target_axis] - 1 - index if spec.row_flip else index
            line = pixels[row:row+1, :]
        else:
            col = shape[target_axis] - 1 - index if spec.col_flip else index
            line = pixels[:, col:col+1]
        insert_slice(slab, source_plane, source_index, line)
    return extract_slice(slab, plane, 0)


def exercise_image(conn, ex_id, plane, index):
    ex = svc._exercise_row(conn, ex_id, student=True)
    return image_frame(load_case(ex["case_id"]), plane, index)


def label_frame(conn, settings, lv_id, plane, index, mode, include_gt):
    lv = svc.get_label_version(conn, lv_id)
    case = load_case(lv["case_id"])
    frame = image_frame(case, plane, index)
    index = frame["slice_index"]
    if mode in ("classes", "raw"):
        from . import bi_jros
        vol = bi_jros.edited_volume(conn, lv_id) if mode == "classes" else bi_jros.raw_output(conn, lv_id)[0]
        labels = extract_slice(vol, plane, index)
    elif lv["storage"] == "case_npz":
        cfg = svc._cfg_case(settings, case.case_id, conn)
        labels = case.target_slice(plane, index, cfg["training_target"]["foreground_labels"])
    else:
        rows = conn.execute("SELECT slice_index, mask, height, width FROM label_slices WHERE label_version_id=?", (lv_id,))
        slices = ((r["slice_index"], unpack_blob(r["mask"], r["height"], r["width"])) for r in rows)
        labels = sparse_frame(case.image.shape, lv["plane"], slices, plane, index)
    frame["labels"] = encode_labels(labels)
    if include_gt and case.label is not None:
        cfg = svc._cfg_case(settings, case.case_id, conn)
        frame["gt"] = encode_labels(case.target_slice(plane, index, cfg["training_target"]["foreground_labels"]))
    return frame


def result_frame(conn, settings, attempt_id, plane, index, layer):
    # Keep exactly the release condition and scoring scope of the result page.
    result = svc.attempt_result(conn, settings, attempt_id)
    ex = result["exercise"]
    case = load_case(ex["case_id"])
    frame = image_frame(case, plane, index)
    if layer != "image":
        import base64
        def scored_slices():
            for s in result["slices"]:
                raw = s[layer] or s["gt_mask"]
                yield s["slice_index"], np.frombuffer(base64.b64decode(raw), np.uint8).reshape(s["height"], s["width"])
        pixels = sparse_frame(case.image.shape, ex["plane"], scored_slices(), plane, frame["slice_index"])
        frame["labels"] = encode_labels(pixels)
    return frame
