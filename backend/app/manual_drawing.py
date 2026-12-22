"""Image-only blank drafts and direct edits on versioned segmentation volumes."""

import hashlib
import json
from uuid import uuid4

import numpy as np

from . import imaging_workspace as ws
from .imaging import PLANES, decode_mask, n_slices, slice_shape


def create(conn, case, task, request_id):
    sig = ws.signature(["manual_draft", case.case_id, task["task_id"]])
    existing = ws.replay(conn, request_id, sig)
    if existing:
        return existing
    arrays, coverage, metadata = blank_draft(case, task)
    return ws.new_run(conn, uuid4().hex, case.case_id, task["task_id"], "manual_drawing",
                      task["plane"], arrays, coverage, metadata, sig, creation_request_id=request_id)


def blank_draft(case, task):
    """Prepare an empty volume without opening a transaction or creating a receipt."""
    shape = case.image.shape
    ids = sorted(int(k) for k in task["labels"] if int(k) > 0)
    if task["protocol"] == "overlap":
        arrays = {v: np.zeros(shape, dtype=bool) for v in ids}
    else:
        arrays = np.zeros(shape, dtype=np.min_scalar_type(max(ids)))
    metadata = {
        "method_id": "manual_drawing", "family": "manual", "run_mode": "manual",
        "case_id": case.case_id, "task_id": task["task_id"], "label_schema_id": task["label_schema_id"],
        "image_sha256": case.meta.get("sha256"), "editable_label_ids": ids,
        "geometry": {key: case.meta[key] for key in ("shape", "spacing_mm", "canonical_affine",
                     "orig_shape", "orig_affine", "native_to_canonical", "canonical_to_native") if key in case.meta},
    }
    coverage = {"scope": "manual", "target_ids": [], "plane": task["plane"]}
    return arrays, coverage, metadata


def save(conn, row, body):
    vid, rid = row["id"], body["request_id"]
    sig = ws.signature(["manual_edit", vid, body])
    with ws.write(conn):
        existing = ws.replay(conn, rid, sig)
        if existing:
            return existing
        row = ws.version(conn, vid)
        ws.writable(row, body["expected_revision"])
        arrays = ws.volume(conn, vid, row["revision"])
        shape = next(iter(arrays.values())).shape
        plane, index, value = body["plane"], body["slice_index"], body["label_value"]
        if index >= n_slices(shape, plane):
            ws.fail(422, "切片索引超出原图范围")
        labels, before, protected = ws.planes(arrays, plane, index, value)
        after = before.copy()
        touched = np.zeros_like(before)
        height, width = before.shape
        for key in ("manual_add", "manual_remove"):
            stroke = body.get(key)
            if stroke is None:
                continue
            x, y, r, b = ws.rect(stroke["bbox"], (height, width))
            pixels = decode_mask(stroke["mask"], b-y, r-x).astype(bool)
            touched[y:b, x:r] |= pixels
            after[y:b, x:r][pixels] = key == "manual_add"
        if not np.any(touched):
            ws.fail(422, "请提供至少一个画笔或橡皮像素")
        after[protected] = False
        touched[protected] = False
        digest = hashlib.sha256(after.astype(np.uint8).tobytes()).hexdigest()
        ys, xs = np.nonzero(touched)
        if not len(xs):
            reply = {"label_version_id": vid, "revision": row["revision"], "edit_id": None, "mask_digest": digest}
        else:
            box = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
            ctx = {"plane": plane, "slice_index": index, "label_value": value, "box": box}
            edit = {"ctx": ctx, "row": row, "arrays": arrays, "labels": labels,
                    "before_mask": before, "after_mask": after, "mask_digest": digest}
            reply = ws.save_edit(conn, edit, touched)
        return ws.record(conn, rid, sig, reply)


def active_edits(conn, row, value=None):
    """Follow the content at each actual edit back to its parent, across restores and forks."""
    return conn.execute(
        """WITH RECURSIVE lineage(content_id) AS (
               SELECT content_id FROM imaging_history WHERE version_id=? AND revision=?
               UNION ALL
               SELECT parent.content_id FROM lineage
               JOIN imaging_history edit ON edit.content_id=lineage.content_id AND edit.action='edit'
               JOIN imaging_history parent ON parent.version_id=edit.version_id AND parent.revision=edit.revision-1
           )
           SELECT edit.plane, edit.slice_index, edit.label_value, edit.delta
           FROM lineage JOIN imaging_history edit ON edit.content_id=lineage.content_id AND edit.action='edit'
           WHERE (? IS NULL OR edit.label_value=?)""",
        (row["id"], row["revision"], value, value),
    )


def observed_voxels(edit, shape, manual_only):
    delta = json.loads(edit["delta"])
    x, y, r, b = delta["bbox"]
    if delta.get("source") == "manual_drawing":
        mask = decode_mask(delta["observed_mask"], b-y, r-x)
    elif manual_only:
        return None
    else:
        mask = decode_mask(delta["add_mask"], b-y, r-x) | decode_mask(delta["remove_mask"], b-y, r-x)
    ys, xs = np.nonzero(mask)
    ys, xs = ys + y, xs + x
    source = PLANES[edit["plane"]]
    coords = [None] * 3
    coords[source.fixed_axis] = np.full(xs.shape, edit["slice_index"], dtype=np.intp)
    coords[source.row_axis] = shape[source.row_axis] - 1 - ys if source.row_flip else ys
    coords[source.col_axis] = shape[source.col_axis] - 1 - xs if source.col_flip else xs
    return tuple(coords)


def observed_slice(conn, row, shape, plane, index, value, manual_only=True):
    area = np.zeros(slice_shape(shape, plane), dtype=bool)
    target = PLANES[plane]
    for edit in active_edits(conn, row, value):
        if edit["plane"] == plane and edit["slice_index"] != index:
            continue
        coords = observed_voxels(edit, shape, manual_only)
        if coords is None:
            continue
        selected = coords[target.fixed_axis] == index
        ys, xs = coords[target.row_axis][selected], coords[target.col_axis][selected]
        area[area.shape[0]-1-ys if target.row_flip else ys,
             area.shape[1]-1-xs if target.col_flip else xs] = True
    return area
