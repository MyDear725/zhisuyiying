"""Doctor-approved, local per-dataset/per-age Ours updates. No dataset GT is loaded."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import time
import uuid
from zipfile import ZipFile

import nibabel as nib
import numpy as np
from fastapi import BackgroundTasks, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from starlette.background import BackgroundTask

from . import db, imaging_workspace as ws, method_registry, store
from .segmentation_methods import ours_medsam2 as ours
from .services import ServiceError


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_revision: int = Field(ge=0)
    confirmed: StrictBool
    parent_id: int | None
    next_case: str | None


def sha(data):
    return hashlib.sha256(data).hexdigest()


def _context(conn, settings, vid):
    v = ws.version(conn, vid)
    task = method_registry.task_for(v["task_id"], conn)
    run = ws.run_record(v)
    meta = run["metadata"]
    if (not ours.supports(task) or v["method_id"] != ours.METHOD or run["coverage"].get("scope") != "volume"
            or set(run["coverage"].get("target_ids", [])) != set(range(1, 27))):
        ws.fail(422, "当前仅支持 Ours 的 26 类整卷标注")
    index = ours.sample_index(settings, v["task_id"], conn)
    sample = index.get(v["case_id"], {})
    group = ours.age_group(sample.get("age_months"))
    if (not group or sample.get("sequence") != "T1" or meta.get("age_group") != group
            or meta.get("checkpoint_sha256") != ours.CHECKPOINTS[group]
            or meta.get("encoder_sha256") != ours.ENCODER_SHA256
            or meta.get("label_schema_id") != task["label_schema_id"]):
        ws.fail(409, "标注版本的月龄组、类别或基座信息不匹配")
    return v, group, index


def _options(conn, settings, vid):
    v, group, samples = _context(conn, settings, vid)
    tid = v["task_id"]
    current = conn.execute("""SELECT id,generation FROM imaging_learning
        WHERE task_id=? AND age_group=? AND status='published' ORDER BY id DESC LIMIT 1""", (tid, group)).fetchone()
    parent = current["id"] if current else None
    generation = current["generation"] if current else 0
    result = dict(age_group=group, parent_id=parent, generation=generation, choices=[], job=None, blocked=None)
    job = conn.execute("""SELECT id,generation,status,source_revision,next_case,next_id,reason,head_sha,receipt,expires
        FROM imaging_learning WHERE source_id=? ORDER BY id DESC LIMIT 1""", (vid,)).fetchone()
    if job:
        info = dict(job)
        info["receipt"] = json.loads(job["receipt"]) if job["receipt"] else None
        info["next_run"] = ws.run_record(ws.version(conn, job["next_id"])) if job["next_id"] else None
        if info["status"] not in ("published", "failed") and job["expires"] <= time.time():
            info.update(status="failed", reason="任务中断或超时，可重新提交。")
        result["job"] = info
        if info["status"] != "failed":
            return result
    if conn.execute("""SELECT 1 FROM imaging_learning WHERE task_id=? AND source_case=?
                       AND status='published'""", (tid, v["case_id"])).fetchone():
        result["blocked"] = "本例已用于微调，重新打开的版本不会重复训练。"
    elif conn.execute("""SELECT 1 FROM imaging_learning WHERE task_id=? AND age_group=?
                      AND status IN ('queued','training','predicting') AND expires>?""",
                      (tid, group, time.time())).fetchone():
        result["blocked"] = "同月龄组已有微调任务，完成后请刷新。"
    elif conn.execute("SELECT 1 FROM imaging_versions WHERE task_id=? AND case_id=? AND id>?",
                      (tid, v["case_id"], vid)).fetchone():
        result["blocked"] = "已有更新的标注版本，请从最新版本确认。"
    else:
        for row in conn.execute("""SELECT case_id,image_file FROM cases c WHERE dataset_id=?
                AND NOT EXISTS (SELECT 1 FROM imaging_versions WHERE task_id=c.dataset_id AND case_id=c.case_id)
                ORDER BY image_file,case_id""", (tid,)):
            s = samples.get(row["case_id"], {})
            if s.get("sequence") == "T1" and ours.age_group(s.get("age_months")) == group:
                result["choices"].append(dict(case_id=row["case_id"], name=row["image_file"], months=s["age_months"]))
    return result


def _verified(case_id, settings, tid, group, expected_sha=None):
    case = store.load_image_case(case_id)
    if (case.meta["dataset_id"] != tid or ours.age_group(ours._sample(settings, case).get("age_months")) != group
            or (expected_sha and case.meta.get("sha256") != expected_sha)):
        ws.fail(409, "样本、月龄组或影像校验码已经变化")
    reason = ours.availability(case, settings)
    if reason:
        ws.fail(409, reason)
    return case


def _native_labels(conn, case, original, vid, revision):
    labels = ws.volume(conn, vid, revision)[0]
    if (labels.shape != case.image.shape or labels.dtype.kind not in "iu" or labels.min() < 0
            or labels.max() > 26 or not labels.any()):
        ws.fail(422, "整例标注为空、类别越界或尺寸不匹配")
    source = nib.load(original)
    canonical = nib.as_closest_canonical(source)
    affine = canonical.affine.copy()
    affine[:3] *= {"meter": 1000., "micron": 0.001}.get(source.header.get_xyzt_units()[0], 1.)
    if canonical.shape != labels.shape or not np.allclose(affine, case.meta["canonical_affine"], rtol=0, atol=1e-4):
        ws.fail(422, "原图与标注网格不匹配")
    orient = nib.orientations
    transform = orient.ornt_transform(orient.io_orientation(canonical.affine), orient.io_orientation(source.affine))
    native = orient.apply_orientation(labels, transform)
    header = source.header.copy()
    header.set_data_dtype(np.uint8)
    out = nib.Nifti1Image(native.astype(np.uint8), source.affine, header)
    out.set_qform(source.get_qform(), int(source.header["qform_code"]))
    out.set_sform(source.get_sform(), int(source.header["sform_code"]))
    return out


def submit(conn, settings, vid, body):
    if not body.confirmed:
        ws.fail(422, "请确认已核对整例并同意本机微调")
    v, group, _ = _context(conn, settings, vid)
    image_sha = ws.run_record(v)["metadata"].get("image_sha256")
    if not image_sha or v["revision"] != body.expected_revision:
        ws.fail(409, "影像或版本已更新，请重新复核")
    case = _verified(v["case_id"], settings, v["task_id"], group, image_sha)
    with ws.write(conn):
        conn.execute("""UPDATE imaging_learning SET status='failed',reason='任务中断或超时，可重新提交。'
            WHERE status IN ('queued','training','predicting') AND expires<=?""", (time.time(),))
        options = _options(conn, settings, vid)
        job = options["job"]
        if job and job["status"] != "failed":
            if job["next_case"] != body.next_case:
                ws.fail(409, "本轮已提交，无法更换下一例")
            return None
        if options["blocked"] or body.parent_id != options["parent_id"]:
            ws.fail(409, options["blocked"] or "同组权重已更新，请刷新后确认。")
        if body.next_case is not None and body.next_case not in [c["case_id"] for c in options["choices"]]:
            ws.fail(409, "下一例必须是本数据集同月龄组未开始的 T1 样本")
        if ws.version(conn, vid)["revision"] != body.expected_revision:
            ws.fail(409, "标注有更新，请先重新复核")
        _native_labels(conn, case, ours._native(settings, case), vid, body.expected_revision)
        conn.execute("UPDATE imaging_versions SET completed=1 WHERE id=?", (vid,))
        return conn.execute("""INSERT INTO imaging_learning(task_id,age_group,base_sha,source_id,source_revision,
            source_case,source_sha,next_case,parent_id,generation,status,created_at,expires)
            VALUES(?,?,?,?,?,?,?,?,?,?,'queued',?,?)""",
            (v["task_id"], group, ours.CHECKPOINTS[group], vid, v["revision"], v["case_id"], image_sha,
             body.next_case, body.parent_id, options["generation"] + 1, db.now_iso(), time.time() + 2400)).lastrowid


def _check_head(row):
    if not row["head"] or sha(row["head"]) != row["head_sha"] or ours.CHECKPOINTS[row["age_group"]] != row["base_sha"]:
        ws.fail(409, "本轮权重校验失败")
    with np.load(io.BytesIO(row["head"]), allow_pickle=False) as data:
        if (data["group"].item() != row["age_group"] or data["weight"].shape != (27, 32, 1, 1, 1)
                or data["bias"].shape != (27,) or not np.isfinite(data["weight"]).all()
                or not np.isfinite(data["bias"]).all()):
            ws.fail(409, "输出层格式不匹配")


def _train(conn, settings, job):
    vid, group = job["source_id"], job["age_group"]
    v, current, _ = _context(conn, settings, vid)
    if current != group or not v["completed"] or v["revision"] != job["source_revision"]:
        ws.fail(409, "确认的标注版本不一致")
    case = _verified(v["case_id"], settings, v["task_id"], group, job["source_sha"])
    original = ours._native(settings, case)
    with tempfile.TemporaryDirectory(prefix="zsy-update-") as tmp:
        work = Path(tmp)
        if job["parent_id"]:
            parent = conn.execute("SELECT * FROM imaging_learning WHERE id=? AND status='published'",
                                  (job["parent_id"],)).fetchone()
            if not parent or parent["task_id"] != job["task_id"] or parent["age_group"] != group:
                ws.fail(409, "上一轮权重不兼容")
            _check_head(parent)
            (work / "head.npz").write_bytes(parent["head"])
            (work / "replay.npz").write_bytes(parent["memory"])
        for name, revision in (("approved", v["revision"]), ("initial", 0)):
            nib.save(_native_labels(conn, case, original, vid, revision), work / (name + ".nii.gz"))
        ours.run_update_worker("adapt", group, original, work)
        head = (work / "candidate.npz").read_bytes()
        memory = (work / "memory.npz").read_bytes()
        receipt = json.loads((work / "update.json").read_text(encoding="utf-8"))
        if not (0 <= receipt["loss_after"] < receipt["loss_before"] and receipt["max_weight_delta"] > 0):
            ws.fail(409, "训练检查未通过，未发布本轮权重")
        job.update(head=head, head_sha=sha(head))
        _check_head(job)
        return memory, receipt

def execute(settings, jid, engine_lock):
    from .imaging_routes import validate_whole_volume

    conn = db.connect(settings.db_path)
    try:
        with engine_lock:
            started = time.perf_counter()
            with ws.write(conn):
                if not conn.execute("""UPDATE imaging_learning SET status='training', expires=?
                        WHERE id=? AND status='queued'""", (time.time() + 2100, jid)).rowcount:
                    return
            job = dict(conn.execute("SELECT * FROM imaging_learning WHERE id=?", (jid,)).fetchone())
            tid, next_case = job["task_id"], job["next_case"]
            if next_case:
                target = _verified(next_case, settings, tid, job["age_group"])
            memory, receipt = _train(conn, settings, job)
            trained = time.perf_counter()
            receipt["training_stage_seconds"] = round(trained - started, 2)
            if next_case:
                with ws.write(conn):
                    if not conn.execute("UPDATE imaging_learning SET status='predicting' WHERE id=? AND status='training'",
                                        (jid,)).rowcount:
                        return
                result = method_registry.run_method(next_case, tid, ours.METHOD, {}, conn, settings, ours_update=job)
                validate_whole_volume(result, target.image.shape, range(1, 27))
                if (result["metadata"].get("head_sha256") != job["head_sha"] or not result["volume"].any()
                        or result["metadata"].get("image_sha256") != target.meta["sha256"]):
                    ws.fail(409, "新初稿为空或权重、原图校验失败")
                receipt["prediction_stage_seconds"] = round(time.perf_counter() - trained, 2)
            receipt["elapsed_seconds"] = round(time.perf_counter() - started, 2)
            # Publish the new weights and next draft together, or neither.
            with ws.write(conn):
                if conn.execute("SELECT status FROM imaging_learning WHERE id=?", (jid,)).fetchone()[0] not in (
                        "training", "predicting"):
                    return
                next_id = None
                if next_case:
                    if conn.execute("SELECT 1 FROM imaging_versions WHERE case_id=? AND task_id=?",
                                    (next_case, tid)).fetchone():
                        ws.fail(409, "下一例已有其他草稿，请换一例重试")
                    run = ws.new_run(conn, uuid.uuid4().hex, next_case, tid, ours.METHOD,
                                     result["coverage"]["plane"], result["volume"], result["coverage"],
                                     result["metadata"], ws.signature(["ours", jid, job["head_sha"]]),
                                     in_transaction=True)
                    next_id = run["label_version_id"]
                conn.execute("""UPDATE imaging_learning SET status='published',head=?,head_sha=?,memory=?,
                    receipt=?,next_id=? WHERE id=?""", (job["head"], job["head_sha"], memory,
                                                        json.dumps(receipt, allow_nan=False), next_id, jid))
    except Exception as exc:
        conn.rollback()
        reason = exc.message if isinstance(exc, ServiceError) else "任务失败，请核对模型依赖、磁盘和影像文件"
        with ws.write(conn):
            conn.execute("""UPDATE imaging_learning SET status='failed',reason=? WHERE id=?
                         AND status IN ('training','predicting','queued')""", (reason, jid))
    finally:
        conn.close()


def build_bundle(conn, settings, vid, work):
    row = conn.execute("SELECT * FROM imaging_learning WHERE source_id=? AND status='published'", (vid,)).fetchone()
    if not row:
        ws.fail(404, "该版本尚未完成微调")
    _check_head(row)
    group = row["age_group"]
    tid = row["task_id"]
    task = method_registry.task_for(tid, conn)
    if not ours.supports(task):
        ws.fail(409, "数据集标签定义已经变化")
    _verified(row["source_case"], settings, tid, group, row["source_sha"])
    (work / "head.npz").write_bytes(row["head"])
    ours.run_update_worker("export", group, "-", work)
    path = work / f"ours-{group}-round-{row['generation']}.zip"
    manifest = dict(task_id=tid, labels=task["labels"], age_group=group, generation=row["generation"],
                    base_sha256=row["base_sha"], encoder_sha256=ours.ENCODER_SHA256, head_sha256=row["head_sha"],
                    model_sha256=ours.digest(work / "model.pt"), samples=[])
    with ZipFile(path, "w") as z:
        z.write(work / "model.pt", "model.pt")
        z.writestr("README.txt", "在原 Ours 模型包中用 infer.py --checkpoint 指定 model.pt。保留原 MedSAM2 编码器及依赖。"
                   "仅含本数据集同月龄组到本轮为止已确认并成功用于微调的样本。标签来自人工确认版本，未经独立验证。"
                   "包含私有影像与权重，仅供授权环境使用。")
        parent = None
        for r in conn.execute("""SELECT id,source_id,source_case,source_revision,source_sha,parent_id,head_sha,receipt,generation
                              FROM imaging_learning WHERE task_id=? AND age_group=? AND status='published'
                              AND generation<=? ORDER BY generation""", (tid, group, row["generation"])):
            case = store.load_image_case(r["source_case"])
            original = ours._native(settings, case)
            if (r["parent_id"] != parent or case.meta["dataset_id"] != tid or not original
                    or ours.digest(original) != r["source_sha"]):
                ws.fail(409, "样本来源或训练链校验失败")
            parent = r["id"]
            prefix = f"{r['generation']:04d}"
            fname = prefix + (".nii.gz" if original.name.endswith(".gz") else ".nii")
            z.write(original, "images/" + fname)
            out = _native_labels(conn, case, original, r["source_id"], r["source_revision"])
            label = work / "labels.nii.gz"
            nib.save(out, label)
            z.write(label, "labels/" + prefix + ".nii.gz")
            manifest["samples"].append(dict(r) | dict(receipt=json.loads(r["receipt"]), image="images/" + fname,
                                                  label="labels/" + prefix + ".nii.gz", label_sha256=ours.digest(label)))
        if parent != row["id"] or len(manifest["samples"]) != row["generation"]:
            ws.fail(409, "本轮历史不完整")
        z.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
    return path


def mount(router, conn_dep, settings_dep, engine_lock):
    base = "/imaging/versions/{vid}/learning"

    @router.get(base)
    def options(vid: int, conn=Depends(conn_dep), settings=Depends(settings_dep)):
        return _options(conn, settings, vid)

    @router.post(base)
    def start(vid: int, body: Approval, tasks: BackgroundTasks, conn=Depends(conn_dep), settings=Depends(settings_dep)):
        jid = submit(conn, settings, vid, body)
        if jid:
            tasks.add_task(execute, settings, jid, engine_lock)
        return _options(conn, settings, vid)

    @router.get(base + "/bundle")
    def export(vid: int, conn=Depends(conn_dep), settings=Depends(settings_dep)):
        temp = tempfile.TemporaryDirectory(prefix="zsy-ours-export-")
        try:
            path = build_bundle(conn, settings, vid, Path(temp.name))
            return FileResponse(path, filename=path.name, media_type="application/zip",
                                headers={"Cache-Control": "no-store"}, background=BackgroundTask(temp.cleanup))
        except Exception:
            temp.cleanup()
            raise
