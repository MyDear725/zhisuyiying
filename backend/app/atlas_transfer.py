"""One labelled 3-D support case, one unlabelled target, and a reviewable warped label volume."""
import gzip
import hashlib
import io
import json
from pathlib import Path
from uuid import uuid4

import nibabel as nib
import numpy as np

from . import bi_jros, db, services as svc, workflow
from .imaging import extract_slice, n_slices
from .store import load_case

GRID = (160, 192, 224)
FILE_LIMIT = 64 * 1024 * 1024
ENDPOINT = "/api/admin/assistant/atlas-transfer"
BODY_LIMIT = 3 * FILE_LIMIT + 32 * 1024


def read_volume(file, title, *, mask=False):
    name = Path((file.filename or "").replace("\\", "/")).name
    if not name.lower().endswith((".nii", ".nii.gz")):
        raise svc.ServiceError(422, title + "请选择 .nii 或 .nii.gz 文件")
    data = file.file.read(FILE_LIMIT + 1)
    if len(data) > FILE_LIMIT:
        raise svc.ServiceError(413, title + "超过 64 MiB")
    try:
        if data.startswith(b"\x1f\x8b"):
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                data_bytes = stream.read(FILE_LIMIT + 1)
            if len(data_bytes) > FILE_LIMIT:
                raise svc.ServiceError(413, title + "解压后超过 64 MiB")
        else:
            data_bytes = data
        source = nib.Nifti1Image.from_bytes(data_bytes)
        if sorted(source.shape) != sorted(GRID) or source.get_data_dtype().kind not in "iuf":
            raise ValueError("需要 OASIS 预处理的三维脑 MRI 网格 160×192×224")
        if source.header.get_xyzt_units()[0] not in ("unknown", "mm"):
            raise ValueError("请先将空间单位转换为毫米")
        canon = nib.as_closest_canonical(source)
        if canon.shape != GRID or not np.isfinite(canon.affine).all() or not np.allclose(canon.affine[:3, :3], np.eye(3), atol=1e-3):
            raise ValueError("当前支持转为 RAS 后 160×192×224、1 mm 的正交网格")
        arr = np.asanyarray(canon.dataobj)
        if not np.isfinite(arr).all():
            raise ValueError("存在 NaN 或无穷值")
        if mask:
            if arr.min() != 0 or arr.max() > 255 or arr.max() < 1 or not np.equal(arr, arr.astype(np.uint8)).all():
                raise ValueError("标签需包含背景 0 和至少一个 1–255 的整数前景编号")
            arr = arr.astype(np.uint8)
        else:
            arr = arr.astype(np.float32)
            if not np.isfinite(arr).all() or arr.min() == arr.max():
                raise ValueError("影像强度无有效变化")
    except svc.ServiceError:
        raise
    except Exception as exc:
        raise svc.ServiceError(422, f"{title}读取失败：{exc}") from exc
    meta = {"orig_shape": list(source.shape), "orig_affine": source.affine.tolist(),
            "orig_axcodes": list(nib.aff2axcodes(source.affine)), "canonical_affine": canon.affine.tolist(),
            "canonical_axcodes": ["R", "A", "S"], "spacing_mm": [1.0, 1.0, 1.0], "shape": list(GRID),
            "image_file": name[:160], "sha256": hashlib.sha256(data).hexdigest()}
    return arr, meta


def _register_target(conn, settings, case_id, target, meta):
    low, high = np.percentile(target, [1, 99])
    meta = {**meta, "case_id": case_id, "dataset_id": "uploaded_brain", "plane": "coronal", "modality": "MRI",
            "p_low": float(low), "p_high": float(high), "intensity_min": float(target.min()), "intensity_max": float(target.max())}
    conn.execute(
        "INSERT INTO cases(case_id,image_file,label_file,split,modality,shape_json,spacing_json,orig_axcodes,"
        "canon_axcodes,affine_json,p_low,p_high,created_at,dataset_id) VALUES (?,?,'','eval','MRI',?,? ,?,'RAS',?,?,?,?, 'uploaded_brain')",
        (case_id, meta["image_file"], json.dumps(meta["shape"]), json.dumps(meta["spacing_mm"]),
         "".join(meta["orig_axcodes"]), json.dumps(meta["canonical_affine"]), meta["p_low"], meta["p_high"], db.now_iso()))
    folder = settings.derived_dir / "uploaded_brain" / "cases"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (case_id + ".npz")
    try:
        np.savez_compressed(path, image=target, meta=json.dumps(meta))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return path


def _existing(conn, request_id, signature):
    row = conn.execute("SELECT r.id,i.metadata_json FROM annotation_requests a JOIN annotation_runs r ON r.id=a.run_id "
                       "LEFT JOIN model_inferences i ON i.label_version_id=r.label_version_id AND i.slice_index=-1 "
                       "WHERE a.id=?", (request_id,)).fetchone()
    if row:
        if json.loads(row[1] or "{}").get("input_signature") != signature:
            raise svc.ServiceError(409, "该请求编号已用于其他输入")
        return workflow.get_run(conn, row[0])


def transfer(conn, settings, reference_file, label_file, target_file, case_id, request_id):
    if bool(target_file) == bool(case_id):
        raise svc.ServiceError(422, "请选择一个已有目标病例，或上传一份待分割影像")
    reference, ref = read_volume(reference_file, "参考 MRI")
    labels, seg = read_volume(label_file, "参考标签", mask=True)
    if not np.allclose(ref["canonical_affine"], seg["canonical_affine"], atol=1e-3, rtol=0):
        raise svc.ServiceError(422, "参考影像与参考标签的空间不一致")
    if target_file:
        target, target_meta = read_volume(target_file, "待分割 MRI")
        case_id = "upload_" + uuid4().hex[:16]
        target_key = target_meta["sha256"]
    else:
        row = conn.execute("SELECT 1 FROM cases WHERE case_id=? AND dataset_id='oasis_local' AND split!='reference'", (case_id,)).fetchone()
        if not row:
            raise svc.ServiceError(422, "请选择已导入的 OASIS 目标病例")
        case = load_case(case_id)
        target, target_meta = case.image, case.meta
        target_key = hashlib.sha256(np.ascontiguousarray(target)).hexdigest()
    if target.shape != GRID or not np.allclose(ref["canonical_affine"], target_meta["canonical_affine"], atol=1e-3, rtol=0):
        raise svc.ServiceError(422, "参考与目标需先预处理到同一 OASIS 空间网格")
    if np.array_equal(reference, target):
        raise svc.ServiceError(422, "参考和目标是同一幅影像，请选择另一例目标")
    signature = "/".join((ref["sha256"], seg["sha256"], target_key, "upload" if target_file else case_id))
    previous = _existing(conn, request_id, signature)
    if previous:
        return previous
    raw, info = bi_jros.predict(target, support=(reference, labels))
    info.update({"reference_name": ref["image_file"], "reference_labels_name": seg["image_file"],
                 "reference_sha256": ref["sha256"], "reference_labels_sha256": seg["sha256"],
                 "target_name": target_meta["image_file"], "input_signature": signature})
    packed = io.BytesIO()
    np.savez_compressed(packed, labels=raw)
    masks = {i: (extract_slice(raw, "coronal", i) > 0).astype(np.uint8) for i in range(n_slices(raw.shape, "coronal"))}
    steps = [{"skill": "validate_pair", "status": "done"}, {"skill": "warp_support_labels", "status": "done"},
             {"skill": "human_review", "status": "waiting"}, {"skill": "export", "status": "pending"}]
    run_id = uuid4().hex
    created_path = None
    try:
        with db.transaction(conn):
            conn.execute("BEGIN IMMEDIATE")
            previous = _existing(conn, request_id, signature)
            if previous:
                return previous
            if target_file:
                created_path = _register_target(conn, settings, case_id, target, target_meta)
            pair = (ref["sha256"], seg["sha256"])
            if not conn.execute("SELECT 1 FROM atlas_reference_pairs WHERE image_sha=? AND labels_sha=?", pair).fetchone():
                support_blob = io.BytesIO()
                np.savez_compressed(support_blob, image=reference, labels=labels)
                conn.execute("INSERT INTO atlas_reference_pairs VALUES (?,?,?)", (*pair, support_blob.getvalue()))
            lv = svc._store_label(conn, case_id, "coronal", "auto_candidate", "pending", bi_jros.ATLAS_METHOD, masks,
                                  "teacher", "单参考配准迁移候选", None, "generate", in_transaction=True)
            now = db.now_iso()
            metadata = json.dumps(info, ensure_ascii=False)
            conn.execute("INSERT INTO model_volumes VALUES (?,?,?)", (lv, packed.getvalue(), metadata))
            conn.execute("INSERT INTO model_inferences(label_version_id,slice_index,metadata_json,created_at) VALUES (?,-1,?,?)", (lv, metadata, now))
            conn.execute("INSERT INTO annotation_runs(id,case_id,instruction,method,status,label_version_id,steps_json,created_at,updated_at) "
                         "VALUES (?,?,'依照上传的参考标签分割目标','bi_jros_atlas','awaiting_review',?,?,?,?)",
                         (run_id, case_id, lv, json.dumps(steps), now, now))
            conn.execute("INSERT INTO annotation_requests(id,run_id) VALUES (?,?)", (request_id, run_id))
    except Exception:
        if created_path is not None:
            created_path.unlink(missing_ok=True)
        raise
    return workflow.get_run(conn, run_id)
