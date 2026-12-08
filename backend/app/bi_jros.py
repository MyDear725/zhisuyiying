"""Experimental full-volume Bi-JROS segmentation; immutable raw multiclass output."""
import io
import json
import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from . import db, services as svc
from .config import PROJECT_ROOT
from .imaging import extract_slice, n_slices
from .model_runtime import _LOCK
from .store import load_case

LABELS = [0, 1, 11, 22, 33, 44, 46, 47, 48, 49, 50, 51, 52, 55]
ATLAS_METHOD = "bi_jros_atlas_warp_v1"


def paths():
    return [Path(os.environ.get(k, "__not_configured__")) for k in
            ("ZSYY_MODEL_PYTHON", "ZSYY_BIJROS_SOURCE", "ZSYY_BIJROS_CHECKPOINT")]


def status():
    python, source, checkpoint = paths()
    ready = python.is_file() and checkpoint.is_file() and all((source / f).is_file() for f in ("models.py", "layers.py"))
    return {"id": "bi_jros", "name": "Bi-JROS 全脑分割（实验）", "configured": ready,
            "note": "OASIS整例14类分割，保留原始输出；训练数据重叠未核实，需人工复核。" if ready else "尚未配置Bi-JROS源码与权重"}


def predict(image, support=None, *, native_scores=False):
    if not status()["configured"]:
        raise svc.ServiceError(409, "Bi-JROS未配置")
    if image.shape != (160, 192, 224) or not np.isfinite(image).all():
        raise svc.ServiceError(422, "当前Bi-JROS适配器只接受160×192×224的本地OASIS影像")
    if not _LOCK.acquire(blocking=False):
        raise svc.ServiceError(409, "模型正在处理另一项任务，请稍后重试")
    try:
        python, source, checkpoint = paths()
        with tempfile.TemporaryDirectory(prefix="zsyy-bijros-") as folder:
            inp, out = Path(folder) / "image.npy", Path(folder) / "labels.npy"
            np.save(inp, image, allow_pickle=False)
            command = [str(python), str(PROJECT_ROOT / "scripts" / "bi_jros_worker.py"), "--source", str(source),
                       "--checkpoint", str(checkpoint), "--input", str(inp), "--output", str(out)]
            if native_scores:
                command.append("--native-scores")
            values = LABELS
            if support is not None:
                reference, labels = support
                values = np.unique(labels)
                for option, array in (("reference", reference), ("reference-labels", labels)):
                    path = Path(folder) / (option + ".npy")
                    np.save(path, array, allow_pickle=False)
                    command.extend(["--" + option, str(path)])
            proc = subprocess.run(command,
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if proc.returncode or not out.is_file():
                raise svc.ServiceError(503, "Bi-JROS推理失败：" + proc.stderr[-600:])
            raw = np.load(out, allow_pickle=False)
            if raw.shape != image.shape or not np.isin(raw, values).all():
                raise svc.ServiceError(503, "Bi-JROS输出形状或类别不正确")
            metadata = json.loads(proc.stdout.strip().splitlines()[-1])
            metadata["state"] = "immutable_raw_prediction"
            return raw.astype(np.uint8), metadata
    except subprocess.TimeoutExpired as exc:
        raise svc.ServiceError(504, "Bi-JROS推理超时，未生成替代结果") from exc
    finally:
        _LOCK.release()


def execute(conn, settings, run):
    from . import workflow
    with db.transaction(conn):
        conn.execute("UPDATE annotation_runs SET status='running',updated_at=? WHERE id=?", (db.now_iso(), run["id"]))
    try:
        case = load_case(run["case_id"])
        raw, metadata = predict(case.image)  # No target GT passed to model.
        cfg = svc._cfg_case(settings, run["case_id"], conn)
        plane = cfg["plane"]
        masks = {i: (extract_slice(raw, plane, i) > 0).astype(np.uint8) for i in range(n_slices(raw.shape, plane))}
        lv = svc._store_label(conn, run["case_id"], plane, "auto_candidate", "pending", "bi_jros_seg_decoder_v1", masks,
                              "teacher", "Bi-JROS整例14类原始输出另存；可编辑版本为13个非零类合并，人工修改不覆盖多类原始预测。", None, "generate")
        buffer = io.BytesIO()
        np.savez_compressed(buffer, labels=raw)
        steps = run["steps"]
        steps[1] = {"skill": "bi_jros_segmentation", "status": "done", "detail": "已完成整例真实分割；原始多类输出保留，等待人工复核"}
        steps[2]["status"] = "waiting"
        with db.transaction(conn):
            conn.execute("INSERT INTO model_volumes(label_version_id,labels_npz,metadata_json) VALUES (?,?,?)", (lv, buffer.getvalue(), json.dumps(metadata)))
            conn.execute("INSERT INTO model_inferences(label_version_id,slice_index,metadata_json,created_at) VALUES (?,-1,?,?)", (lv, json.dumps(metadata), db.now_iso()))
            conn.execute("UPDATE annotation_runs SET status='awaiting_review',label_version_id=?,steps_json=?,updated_at=? WHERE id=?",
                         (lv, json.dumps(steps, ensure_ascii=False), db.now_iso(), run["id"]))
        return workflow.get_run(conn, run["id"])
    except Exception as exc:
        detail = exc.message if isinstance(exc, svc.ServiceError) else str(exc)
        with db.transaction(conn):
            conn.execute("UPDATE annotation_runs SET status='failed',error=?,updated_at=? WHERE id=?", (detail[:1000], db.now_iso(), run["id"]))
        raise svc.ServiceError(503, "Bi-JROS任务失败：" + detail[:300]) from exc


def raw_output(conn, lv_id):
    lv = svc.get_label_version(conn, lv_id)
    source = lv["parent_id"] or lv_id
    row = conn.execute("SELECT labels_npz,metadata_json FROM model_volumes WHERE label_version_id=?", (source,)).fetchone()
    if row is None:
        raise svc.ServiceError(404, "此标注没有Bi-JROS原始多类结果")
    with np.load(io.BytesIO(row[0]), allow_pickle=False) as data:
        raw = data["labels"].copy()
    return raw, json.loads(row[1])


def evaluate(conn, lv_id):
    lv = svc.get_label_version(conn, lv_id)
    raw, metadata = raw_output(conn, lv_id)
    if lv["method"] == ATLAS_METHOD:
        raise svc.ServiceError(409, "参考标签由用户定义，尚无核实的同类别目标标注用于比较")
    gt = load_case(lv["case_id"]).label  # Explicit post-hoc evaluation only.
    if gt is None:
        raise svc.ServiceError(409, "该目标影像没有参考标签")
    scores = {}
    for v in LABELS[1:]:
        p, g = raw == v, gt == v
        denominator = int(p.sum()) + int(g.sum())
        scores[str(v)] = 2 * int((p & g).sum()) / denominator if denominator else None
    return {"scope": "immutable_raw_multiclass_prediction", "per_class_dice": scores,
            "macro_dice": float(np.mean([v for v in scores.values() if v is not None])),
            "checkpoint_sha256": metadata["checkpoint_sha256"],
            "note": "原始预测与本地Testseg的13类平均一致性；训练重叠及参考标签来源未核实，不是独立科研评测。人工编辑未计入。"}


def edited_volume(conn, lv_id):
    from .imaging import insert_slice
    lv = svc.get_label_version(conn, lv_id)
    raw, _ = raw_output(conn, lv_id)
    for row in conn.execute("SELECT * FROM multiclass_edits WHERE label_version_id=?", (lv_id,)):
        shape = extract_slice(raw, lv["plane"], row["slice_index"]).shape
        insert_slice(raw, lv["plane"], row["slice_index"], np.frombuffer(row["labels"], np.uint8).reshape(shape))
    return raw


def edit_slice(conn, lv_id, index):
    from .imaging import encode_labels
    lv = svc.get_label_version(conn, lv_id)
    raw, metadata = raw_output(conn, lv_id)
    if not 0 <= index < n_slices(raw.shape, lv["plane"]):
        raise svc.ServiceError(422, "切片位置超出范围")
    labels = extract_slice(raw, lv["plane"], index).copy()
    row = conn.execute("SELECT * FROM multiclass_edits WHERE label_version_id=? AND slice_index=?", (lv_id, index)).fetchone()
    if row:
        labels = np.frombuffer(row["labels"], np.uint8).reshape(labels.shape).copy()
    return {"labels": encode_labels(labels), "height": labels.shape[0], "width": labels.shape[1],
            "revision": row["revision"] if row else 0, "label_values": metadata.get("label_values", LABELS)}


def save_class(conn, lv_id, index, body):
    import base64
    from .imaging import decode_mask, MaskFormatError, pack_blob
    # Serialize with approval as well as other writers. A stale browser never overwrites a newer draft.
    with db.transaction(conn):
        conn.execute("BEGIN IMMEDIATE")
        lv = svc.get_label_version(conn, lv_id)
        if lv["source"] != "auto_candidate" or lv["review_status"] != "pending":
            raise svc.ServiceError(409, "已确认标注不可修改")
        current = edit_slice(conn, lv_id, index)
        if not body.label_value or body.label_value not in current["label_values"]:
            raise svc.ServiceError(422, "未知类别")
        if body.revision != current["revision"]:
            raise svc.ServiceError(409, "草稿已在另一窗口更新，请重新打开该病例后再编辑")
        h, w = current["height"], current["width"]
        if (body.height, body.width) != (h, w):
            raise svc.ServiceError(422, "掩膜尺寸不一致")
        try:
            mask = decode_mask(body.mask, h, w).astype(bool)
        except MaskFormatError as exc:
            raise svc.ServiceError(422, str(exc)) from exc
        labels = np.frombuffer(base64.b64decode(current["labels"]), np.uint8).reshape(h, w).copy()
        protected = (labels != 0) & (labels != body.label_value)
        blocked = int((mask & protected).sum())
        labels[(labels == body.label_value) & ~mask] = 0
        labels[mask & ~protected] = body.label_value
        conn.execute("INSERT INTO multiclass_edits VALUES (?,?,?,?) ON CONFLICT(label_version_id,slice_index) DO UPDATE SET labels=excluded.labels,revision=excluded.revision",
                     (lv_id, index, labels.tobytes(), current["revision"] + 1))
        conn.execute("UPDATE label_slices SET mask=? WHERE label_version_id=? AND slice_index=?", (pack_blob((labels > 0).astype(np.uint8)), lv_id, index))
        conn.execute("UPDATE review_queue SET status='pending' WHERE label_version_id=? AND slice_index=? AND label_value=?", (lv_id, index, body.label_value))
        conn.execute("INSERT OR REPLACE INTO annotation_resume(label_version_id,slice_index,label_value) VALUES (?,?,?)",
                     (lv_id, index, body.label_value))
        conn.execute("INSERT OR IGNORE INTO annotation_coverage VALUES (?,?)", (lv_id, index))
        conn.execute("INSERT INTO label_reviews(label_version_id,action,actor,note,at) VALUES (?,?,?,?,?)",
                     (lv_id, "edit", "teacher", f"切片 {index} 标签 {body.label_value}；保护其他类别 {blocked} 像素", db.now_iso()))
    return edit_slice(conn, lv_id, index) | {"protected_pixels": blocked}
