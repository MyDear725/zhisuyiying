"""Read and write image-only collaboration volumes using the existing workbench.

The caller owns session/assignment checks, idempotency, and the SQLite transaction.
Model inference is the exception: run it before acquiring the write lock.
"""
import hashlib
import json

import numpy as np

from .. import imaging_routes, imaging_workspace as ws, manual_drawing, method_registry, store
from ..config import get_settings
from ..imaging import PLANES, MaskFormatError, decode_mask, encode_mask, n_slices, normalize_intensity
from ..segmentation_methods import ours_medsam2
from ..services import ServiceError
from .errors import fail, not_found

MANUAL = "manual_drawing"


def _task(conn, dataset_id, task_id):
    task = method_registry.task_for(task_id, conn)
    if dataset_id not in task["compatible_datasets"]:
        fail(422, "INVALID_REQUEST", "数据集与任务不匹配")
    return task


def validate_case(conn, dataset_id, task_id, case_id):
    task = _task(conn, dataset_id, task_id)
    row = conn.execute("SELECT modality FROM cases WHERE case_id=? AND dataset_id=?",
                       (case_id, dataset_id)).fetchone()
    if row is None or not row[0].upper().startswith(task["modality"]):
        fail(422, "INVALID_REQUEST", "病例的数据集或模态与项目任务不匹配")
    return task


def _context(conn, a, settings):
    task = validate_case(conn, a["dataset_id"], a["task_id"], a["case_id"])
    # Never use load_case here: even when a reference exists we may only read the image.
    case = store.load_image_case(a["case_id"], settings=settings)
    if case.case_id != a["case_id"] or case.meta.get("dataset_id", a["dataset_id"]) != a["dataset_id"]:
        not_found()
    return task, case


def _whole_methods(conn, settings, case_id, task):
    for card in method_registry.list_methods(case_id, task["task_id"], conn, settings):
        if card["coverage"]["scope"] != "volume" or card["prompt_requirements"]:
            continue
        if card["method_id"] == ours_medsam2.METHOD and not task.get("ours_t1"):
            card = {**card, "available": False, "reason": "Ours 需要婴幼儿脑 T1 及匹配的标签协议"}
        yield card


def datasets(conn, settings, allowed=None):
    """Probe one representative for discovery. Recheck the *actual* case on start."""
    result = []
    for task in method_registry.tasks(conn):
        tid = task["task_id"]
        for did in task["compatible_datasets"]:
            if allowed is not None and (did, tid) not in allowed:
                continue
            row = conn.execute(
                "SELECT case_id FROM cases WHERE dataset_id=? AND upper(modality) LIKE ? ORDER BY case_id LIMIT 1",
                (did, task["modality"] + "%"),
            ).fetchone()
            if row is None:
                continue
            methods = [dict(method_id=MANUAL, name="手动勾画", available=True, reason="")]
            try:
                cards = list(_whole_methods(conn, settings, row[0], task))
            except (OSError, ValueError, ServiceError):
                # A damaged sample or missing model must not block other datasets or hand drawing.
                cards = [dict(method_id=mid, name=method_registry.NAMES.get(mid, mid),
                              available=False, reason="暂无法核验影像或模型")
                         for mid in task["methods"] if mid != "seeded_region_growing"]
            methods.extend({k: card[k] for k in ("method_id", "name", "available", "reason")} for card in cards)
            labels = {str(k): v for k, v in task["labels"].items() if int(k) > 0}
            result.append(dict(dataset_id=did, task_id=tid, name=task["name"], labels=labels, methods=methods))
    return result


def samples(conn, dataset_id, task_id, settings=None):
    task = _task(conn, dataset_id, task_id)
    profiles = (ours_medsam2.sample_index(settings or get_settings(), task_id, conn)
                if task.get("ours_t1") else {})
    rows = conn.execute(
        "SELECT case_id, image_file FROM cases WHERE dataset_id=? AND upper(modality) LIKE ? ORDER BY case_id",
        (dataset_id, task["modality"] + "%"),
    )
    items = []
    for case_id, name in rows:
        profile = profiles.get(case_id)
        if not isinstance(profile, dict):
            profile = {}
        months = profile.get("age_months")
        if type(months) is not int or not 0 <= months <= 216:
            months = None
        items.append(dict(case_id=case_id, display_name=name if name and task.get("private") else case_id,
                          age_months=months, sequence=profile.get("sequence") or task["series"]))
    return items


def prepare_method(conn, settings, a, method_id):
    task, _ = _context(conn, a, settings)
    if method_id == MANUAL:
        return {"method_id": MANUAL}
    try:
        card = next((m for m in _whole_methods(conn, settings, a["case_id"], task)
                     if m["method_id"] == method_id), None)
    except (OSError, ValueError):
        fail(503, "MODEL_UNAVAILABLE", "无法核验模型，请检查配置或改用手绘")
    if not card:
        fail(422, "INVALID_REQUEST", "当前任务不支持用该方法生成整卷初稿")
    if not card["available"]:
        fail(503, "MODEL_UNAVAILABLE", card["reason"] or "模型暂不可用，请改用手绘")
    return card


def auto_infer(conn, settings, a, method):
    with imaging_routes._engine_lock:
        task, case = _context(conn, a, settings)
        result = method_registry.run_method(a["case_id"], a["task_id"], method["method_id"],
                                            {}, conn, settings)
        imaging_routes.validate_whole_volume(result, case.image.shape, method["target_ids"])
        if not set(method["target_ids"]) <= set(map(int, task["labels"])):
            fail(422, "INVALID_REQUEST", "分割类别与当前任务不匹配")
        return result


def create_version(conn, settings, a, run_id, method_id, prepared=None):
    task, case = _context(conn, a, settings)
    if method_id == MANUAL:
        volume, coverage, meta = manual_drawing.blank_draft(case, task)
    else:
        volume, coverage, meta = prepared["volume"], prepared["coverage"], prepared["metadata"]
        if ((meta["case_id"], meta["task_id"], meta["method_id"]) != (case.case_id, task["task_id"], method_id)
                or meta.get("image_sha256") != case.meta.get("sha256")):
            fail(409, "INVALID_STATE", "初稿来源与所选影像不一致，请重试")
    sig = ws.signature(["collab/v1", a["assignment_id"], case.case_id, task["task_id"], method_id])
    v = ws.new_run(conn, run_id, case.case_id, task["task_id"], method_id, task["plane"],
                   volume, coverage, meta, sig, in_transaction=True)
    return v["label_version_id"]


def _view(conn, settings, a, plane, index, value):
    task, case = _context(conn, a, settings)
    if (plane not in PLANES or not 0 <= index < n_slices(case.image.shape, plane)
            or value <= 0 or str(value) not in task["labels"]):
        fail(422, "INVALID_REGION", "切面、片号或类别不在当前任务范围")
    v = ws.version(conn, a["label_version_id"])
    if (v["case_id"], v["task_id"]) != (case.case_id, task["task_id"]):
        not_found()
    if json.loads(v["metadata"]).get("image_sha256") != case.meta.get("sha256"):
        fail(409, "INVALID_STATE", "影像已更换，请核对版本")
    return case, v


def frame(conn, settings, a, plane, slice_index, label_value, revision, include_labels):
    case, v = _view(conn, settings, a, plane, slice_index, label_value)
    if revision is None:
        revision = a["revision"]
    if not 0 <= revision <= a["revision"]:
        not_found()
    sl = case.image_slice(plane, slice_index)
    lo, hi = case.meta.get("p_low"), case.meta.get("p_high")
    if lo is None or hi is None or hi <= lo:
        lo, hi = np.percentile(sl, [1, 99])
    gray = np.rint(normalize_intensity(sl, float(lo), float(hi)) * 255).astype(np.uint8)
    arrays = ws.volume(conn, v["id"], revision)
    _, mask, protected = ws.planes(arrays, plane, slice_index, label_value)
    out = dict(plane=plane, slice_index=slice_index, label_value=label_value,
               label_version_id=v["id"], revision=revision, width=sl.shape[1], height=sl.shape[0],
               total=n_slices(case.image.shape, plane), image=encode_mask(gray), mask=encode_mask(mask),
               protected_mask=encode_mask(protected), orientation=case.orientation(plane),
               spacing=list(case.spacing2d(plane)))
    if include_labels:
        out["label_layers"] = imaging_routes.display_layers(arrays, plane, slice_index)
    return out


def _rect(box, shape):
    try:
        return ws.rect(box, shape)
    except ServiceError:
        fail(422, "INVALID_REGION", "选框必须位于当前切片内")


def validate_region(conn, settings, a, location):
    case, _ = _view(conn, settings, a, location["plane"], location["slice_index"], location["label_value"])
    _rect(location["box"], case.slice_hw(location["plane"]))


def edit(conn, settings, a, body):
    """Check all requested pixels before applying any changes to the saved volume."""
    plane, index, value = body["plane"], body["slice_index"], body["label_value"]
    _, v = _view(conn, settings, a, plane, index, value)
    if v["id"] != body["label_version_id"] or v["revision"] != body["expected_revision"]:
        fail(409, "STALE_REVISION", "请重新读取掩码", current_revision=v["revision"])
    ws.writable(v, body["expected_revision"])
    arrays = ws.volume(conn, v["id"], v["revision"])
    labels, before, protected = ws.planes(arrays, plane, index, value)
    touched = np.zeros_like(before)
    after = before.copy()
    for key in ("manual_add", "manual_remove"):
        patch = body.get(key)
        if patch is None:
            continue
        x, y, r, b = _rect(patch["bbox"], before.shape)
        try:
            pixels = decode_mask(patch["mask"], b - y, r - x).astype(bool)
        except MaskFormatError:
            fail(422, "INVALID_REGION", "掩码必须与选框大小相符，每个像素为 0 或 1")
        if np.any(touched[y:b, x:r] & pixels):
            fail(422, "INVALID_REGION", "相同像素不能同时添加和移除")
        if np.any(protected[y:b, x:r] & pixels):
            fail(422, "PROTECTED_LABEL", "选区涉及其他类别，本次修改未保存")
        touched[y:b, x:r] |= pixels
        after[y:b, x:r][pixels] = key == "manual_add"
    if np.array_equal(before, after):
        fail(422, "NO_CHANGE", "无有效像素变化")
    ys, xs = np.nonzero(touched)
    box = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
    ctx = dict(plane=plane, slice_index=index, label_value=value, box=box)
    change = dict(row=v, ctx=ctx, arrays=arrays, labels=labels, before_mask=before,
                  after_mask=after, mask_digest=hashlib.sha256(after.tobytes()).hexdigest())
    result = ws.save_edit(conn, change, touched)
    return result["revision"]
