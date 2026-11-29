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


def paths():
    return [Path(os.environ.get(k, "__not_configured__")) for k in
            ("ZSYY_MODEL_PYTHON", "ZSYY_BIJROS_SOURCE", "ZSYY_BIJROS_CHECKPOINT")]


def status():
    python, source, checkpoint = paths()
    ready = python.is_file() and checkpoint.is_file() and all((source / f).is_file() for f in ("models.py", "layers.py"))
    return {"id": "bi_jros", "name": "Bi-JROS 全脑分割（实验）", "configured": ready,
            "note": "OASIS整例14类分割，保留原始输出；训练数据重叠未核实，需人工复核。" if ready else "尚未配置Bi-JROS源码与权重"}


def predict(image):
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
            proc = subprocess.run([str(python), str(PROJECT_ROOT / "scripts" / "bi_jros_worker.py"),
                                   "--source", str(source), "--checkpoint", str(checkpoint), "--input", str(inp), "--output", str(out)],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if proc.returncode or not out.is_file():
                raise svc.ServiceError(503, "Bi-JROS推理失败：" + proc.stderr[-600:])
            raw = np.load(out, allow_pickle=False)
            if raw.shape != image.shape or not np.isin(raw, LABELS).all():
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
    gt = load_case(lv["case_id"]).label  # Explicit post-hoc evaluation only.
    scores = {}
    for v in LABELS[1:]:
        p, g = raw == v, gt == v
        denominator = int(p.sum()) + int(g.sum())
        scores[str(v)] = 2 * int((p & g).sum()) / denominator if denominator else None
    return {"scope": "immutable_raw_multiclass_prediction", "per_class_dice": scores,
            "macro_dice": float(np.mean([v for v in scores.values() if v is not None])),
            "checkpoint_sha256": metadata["checkpoint_sha256"],
            "note": "原始预测与本地Testseg的13类平均一致性；训练重叠及参考标签来源未核实，不是独立科研评测。人工编辑未计入。"}
