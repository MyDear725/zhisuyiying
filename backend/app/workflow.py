"""可追溯的本地标注工作流。固定技能编排与独立模型推理。"""
from __future__ import annotations

import gzip
import io
import json
import zipfile
from uuid import uuid4

import nibabel as nib
import numpy as np

from . import db, services as svc
from .imaging import insert_slice, n_slices
from .store import load_case


def get_run(conn, run_id):
    row = conn.execute("SELECT * FROM annotation_runs WHERE id=?", (run_id,)).fetchone()
    if row is None:
        raise svc.ServiceError(404, "标注任务不存在")
    result = dict(row)
    result["steps"] = json.loads(result.pop("steps_json"))
    if result["label_version_id"]:
        label = svc.get_label_version(conn, result["label_version_id"])
        result["review_status"] = label["review_status"]
        saved = conn.execute("SELECT slice_index FROM annotation_coverage WHERE label_version_id=? ORDER BY rowid DESC LIMIT 1", (label["id"],)).fetchone()
        result["resume_slice"] = saved[0] if saved else None
        reviewed = conn.execute("SELECT id FROM label_versions WHERE parent_id=? AND source='reviewed_label' ORDER BY id DESC LIMIT 1",
                                (label["id"],)).fetchone()
        result["reviewed_label_id"] = reviewed[0] if reviewed else None
        if reviewed:
            result["status"] = "reviewed"
            result["steps"][2]["status"] = "done"
            result["steps"][3]["status"] = "ready"
        elif label["review_status"] == "rejected":
            result["status"] = "rejected"
            result["steps"][2]["status"] = "rejected"
    return result


def list_runs(conn):
    return [get_run(conn, r[0]) for r in conn.execute(
        "SELECT id FROM annotation_runs ORDER BY created_at DESC, rowid DESC LIMIT 50")]


def plan(conn, settings, case_id, instruction, method):
    row = conn.execute("SELECT * FROM cases WHERE case_id=?", (case_id,)).fetchone()
    if row is None:
        raise svc.ServiceError(404, "请先选择已导入病例")
    if method not in ("retrieval_label_transfer_v1", "medsam", "bi_jros"):
        raise svc.ServiceError(409, "请选择受支持的分割工具")
    if row["dataset_id"] not in ("msd_task04_hippocampus", "oasis_local"):
        raise svc.ServiceError(422, "当前标注工作台支持海马与OASIS")
    if method == "bi_jros" and row["dataset_id"] != "oasis_local":
        raise svc.ServiceError(422, "Bi-JROS当前仅支持OASIS全脑数据，不能用于局部海马影像")
    case = load_case(case_id)
    if case.image.ndim != 3 or not np.isfinite(case.image).all():
        raise svc.ServiceError(422, "影像必须为有限数值的三维体数据")
    run_id = uuid4().hex
    steps = [
        {"skill": "validate_image", "status": "done", "detail": f"影像尺寸 {list(case.image.shape)}；校验通过"},
        {"skill": "retrieve_and_transfer", "status": "pending", "detail": "按影像相似度检索参考切片并迁移标签，排除目标影像；不是 one-shot 模型"},
        {"skill": "human_review", "status": "pending", "detail": "人工逐片修正并确认，系统不会自动通过审核"},
        {"skill": "export_and_evaluate", "status": "pending", "detail": "导出原始空间 NIfTI 与来源记录；GT 只用于独立验证"},
    ]
    with db.transaction(conn):
        conn.execute("INSERT INTO annotation_runs(id,case_id,instruction,method,status,steps_json,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                     (run_id, case_id, instruction, method, "planned", json.dumps(steps, ensure_ascii=False), db.now_iso(), db.now_iso()))
    return get_run(conn, run_id)


def execute(conn, settings, run_id):
    run = get_run(conn, run_id)
    if run["method"] != "retrieval_label_transfer_v1":
        raise svc.ServiceError(409, "MedSAM需要在影像上框选，不能执行参考迁移代替模型")
    # Atomic claim: double click / repeated requests cannot generate two candidates.
    with db.transaction(conn):
        claimed = conn.execute("UPDATE annotation_runs SET status='running',updated_at=? WHERE id=? AND status='planned'",
                               (db.now_iso(), run_id)).rowcount
    if not claimed:
        raise svc.ServiceError(409, "该任务已执行或正在执行；请查看任务记录")
    steps = run["steps"]
    try:
        label = svc.generate_candidate(conn, settings, run["case_id"])
        steps[1]["status"] = "done"
        steps[1]["detail"] += f"；生成候选 #{label['id']}"
        steps[2]["status"] = "waiting"
        with db.transaction(conn):
            conn.execute("UPDATE annotation_runs SET status='awaiting_review',label_version_id=?,steps_json=?,updated_at=? WHERE id=?",
                         (label["id"], json.dumps(steps, ensure_ascii=False), db.now_iso(), run_id))
    except Exception as exc:
        steps[1]["status"] = "failed"
        detail = exc.message if isinstance(exc, svc.ServiceError) else str(exc)
        with db.transaction(conn):
            conn.execute("UPDATE annotation_runs SET status='failed',error=?,steps_json=?,updated_at=? WHERE id=?",
                         (detail[:1000], json.dumps(steps, ensure_ascii=False), db.now_iso(), run_id))
        raise svc.ServiceError(503, f"任务执行失败，记录已保留：{detail[:250]}") from exc
    return get_run(conn, run_id)


def label_volume(conn, settings, lv):
    case = load_case(lv["case_id"])
    if lv["storage"] == "db_slices":
        count = conn.execute("SELECT COUNT(*) FROM label_slices WHERE label_version_id=?", (lv["id"],)).fetchone()[0]
        if count != n_slices(case.image.shape, lv["plane"]):
            raise svc.ServiceError(409, "标签切片不完整，不能导出或计算三维指标")
    vol = np.zeros(case.image.shape, np.uint8)
    for i in range(n_slices(vol.shape, lv["plane"])):
        insert_slice(vol, lv["plane"], i, svc.label_mask(conn, settings, lv, i))
    return vol, case


def evaluate(conn, settings, lv_id):
    lv = svc.get_label_version(conn, lv_id)
    if lv["source"] == "dataset_gt":
        raise svc.ServiceError(422, "不能把 GT 自身作为算法结果进行验证")
    pred, case = label_volume(conn, settings, lv)
    if lv["method"] == "medsam_interactive_v1":
        raise svc.ServiceError(409, "当前为框选区域的逐片标注，不能与整例参考标签直接比较；请逐片人工复核。")
    cfg = svc._cfg_case(settings, lv["case_id"], conn)
    gt = np.isin(case.label, cfg["training_target"]["foreground_labels"])
    p = pred.astype(bool)
    intersection = int((p & gt).sum())
    n_pred, n_gt = int(p.sum()), int(gt.sum())
    union = n_pred + n_gt - intersection
    return {"label_version_id": lv_id, "case_id": lv["case_id"], "scope": "whole_volume",
            "dice": 2 * intersection / (n_pred + n_gt) if n_pred + n_gt else 1.0,
            "iou": intersection / union if union else 1.0,
            "predicted_voxels": n_pred, "gt_voxels": n_gt,
            "note": "这是当前病例的功能验证，非独立科研测试；人工修正/查看 GT 后的分数不能宣称模型性能。"}


def export_label(conn, settings, lv_id):
    lv = svc.get_label_version(conn, lv_id)
    vol, case = label_volume(conn, settings, lv)
    canon_affine = np.array(case.meta["canonical_affine"])
    orig_affine = np.array(case.meta["orig_affine"])
    transform = nib.orientations.ornt_transform(nib.orientations.io_orientation(canon_affine),
                                                nib.orientations.io_orientation(orig_affine))
    restored = nib.orientations.apply_orientation(vol, transform).copy()
    if tuple(restored.shape) != tuple(case.meta["orig_shape"]):
        raise svc.ServiceError(422, "标签恢复原始空间失败")
    image = nib.Nifti1Image(restored, orig_affine)
    cfg = svc._cfg_case(settings, lv["case_id"], conn)
    coverage_id = lv["parent_id"] or lv_id
    coverage = [r[0] for r in conn.execute("SELECT slice_index FROM annotation_coverage WHERE label_version_id=? ORDER BY slice_index", (coverage_id,))]
    manifest = {"label": svc.label_info(lv), "case_id": lv["case_id"], "space": "original_image",
                "shape": list(restored.shape), "affine": orig_affine.tolist(),
                "labels": {"0": "background_or_unannotated", "1": cfg["training_target"]["name"] if lv["method"] != "medsam_interactive_v1" else "user_selected_region"},
                "scope": "partial_slices" if lv["method"] == "medsam_interactive_v1" else "whole_volume",
                "saved_slice_indices": coverage,
                "coverage_space": {"space": "canonical_image", "plane": lv["plane"], "index_base": 0, "affine": canon_affine.tolist()},
                "model_inferences": [json.loads(r[0]) for r in conn.execute("SELECT metadata_json FROM model_inferences WHERE label_version_id=?", (coverage_id,))],
                "exported_at": db.now_iso(), "review_status": lv["review_status"],
                "note": "候选不是GT；逐片标注的未处理切片为0，不代表阴性；本地演示不用于诊断。",
                "reviews": [dict(r) for r in conn.execute("SELECT action,actor,note,at FROM label_reviews WHERE label_version_id=? ORDER BY id", (lv_id,))]}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{lv['case_id']}_label_{lv_id}.nii.gz", gzip.compress(image.to_bytes()))
        if lv["method"] == "bi_jros_seg_decoder_v1":
            from .bi_jros import raw_output, edited_volume, LABELS
            raw, provenance = raw_output(conn, lv_id)
            original_raw = nib.orientations.apply_orientation(raw, transform).copy()
            raw_name = f"{lv['case_id']}_bi_jros_raw_multiclass.nii.gz"
            archive.writestr(raw_name, gzip.compress(nib.Nifti1Image(original_raw, orig_affine).to_bytes()))
            edited = nib.orientations.apply_orientation(edited_volume(conn, lv_id), transform).copy()
            edited_name = f"{lv['case_id']}_edited_multiclass.nii.gz"
            archive.writestr(edited_name, gzip.compress(nib.Nifti1Image(edited, orig_affine).to_bytes()))
            manifest["edited_multiclass"] = {"file": edited_name, "label_values": LABELS,
                "review_status": lv["review_status"], "structure_names": "unverified",
                "note": "逐类修正结果；未编辑切片继承原始预测，不代表逐片已审核。旧版二值修改不自动映射为类别。"}
            manifest["primary_annotation_file"] = edited_name
            manifest["raw_model_output"] = {"file": raw_name, "immutable": True, "label_values": LABELS,
                                            "structure_names": "unverified", "provenance": provenance,
                                            "note": "原始多类输出未经过人工修改；主标签文件为可编辑的13类合并二值轮廓。"}
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return buffer.getvalue()
