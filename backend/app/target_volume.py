"""Register single-sequence native NIfTI images and reversible RAS voxel geometry."""
import gzip
import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
from uuid import uuid4

import nibabel as nib
import numpy as np

from . import datasets, db, imaging_workspace as ws
from .imaging import n_slices, slice_shape
from .services import ServiceError

FILE_LIMIT = 512 * 1024 * 1024
VOXEL_LIMIT = 128 * 1024 * 1024


def _copy_limited(source, path):
    digest = hashlib.sha256()
    size = 0
    with path.open("wb") as out:
        while block := source.read(1024 * 1024):
            size += len(block)
            if size > FILE_LIMIT:
                raise ServiceError(413, "影像超过 512 MiB 限制")
            out.write(block)
            digest.update(block)
    return digest.hexdigest()


def _open_volume(path, unpacked):
    if path.name.endswith(".gz"):
        with gzip.open(path, "rb") as stream:
            _copy_limited(stream, unpacked)
        path = unpacked
    source = nib.load(path, mmap=False)
    if not isinstance(source, (nib.Nifti1Image, nib.Nifti2Image)):
        raise ValueError("需要单文件 NIfTI")
    if len(source.shape) != 3 or min(source.shape) < 1:
        raise ValueError("需要三维单序列影像，多时相或多通道请先显式选择序列")
    if math.prod(source.shape) > VOXEL_LIMIT or source.get_data_dtype().kind not in "iuf":
        raise ValueError("不支持的体素数或数值类型")
    native_affine = np.array(source.affine, dtype=float)
    unit = source.header.get_xyzt_units()[0]
    scale = {"meter":1000.0, "mm":1.0, "micron":0.001, "unknown":1.0}.get(unit)
    if scale is None:
        raise ValueError("无法解释空间单位")
    native_affine[:3,:] *= scale
    if not np.isfinite(native_affine).all() or np.linalg.matrix_rank(native_affine[:3,:3]) < 3:
        raise ValueError("无效的原图仿射矩阵")
    orientation = nib.orientations.io_orientation(native_affine)
    canonical_to_native = nib.orientations.inv_ornt_aff(orientation, source.shape)
    affine = native_affine @ canonical_to_native
    return source, orientation, {
        "native_shape": list(source.shape), "orig_shape":list(source.shape),
        "native_affine":native_affine.tolist(), "orig_affine":native_affine.tolist(),
        "canonical_affine":affine.tolist(), "affine":affine.tolist(), "orig_axcodes":list(nib.aff2axcodes(native_affine)),
        "canonical_axcodes":list(nib.aff2axcodes(affine)), "spacing_mm":nib.affines.voxel_sizes(affine).tolist(),
        "native_spacing_mm":nib.affines.voxel_sizes(native_affine).tolist(), "native_units":unit,
        "units_assumption":"mm" if unit == "unknown" else None,
        "canonical_to_native":canonical_to_native.tolist(), "native_to_canonical":np.linalg.inv(canonical_to_native).tolist(),
        "interpolation":"none"}


def _read(path, unpacked, name):
    source, orientation, meta = _open_volume(path, unpacked)
    arr = np.ascontiguousarray(nib.orientations.apply_orientation(source.get_fdata(dtype=np.float32), orientation))
    if not np.isfinite(arr).all():
        raise ValueError("影像含有非有限强度值")
    low, high = np.percentile(arr, [1,99])
    meta.update(shape=list(arr.shape), p_low=float(low), p_high=float(high), intensity_min=float(arr.min()),
                intensity_max=float(arr.max()), image_file=name)
    return arr, meta


def _prepare_reference(path, staging, image_meta, task):
    source, orientation, meta = _open_volume(path, staging / "unpacked-label.nii")
    if not np.allclose(meta["canonical_affine"], image_meta["canonical_affine"], rtol=0, atol=1e-4):
        raise ValueError("参考标签与影像的空间位置或间距不匹配")
    axes = np.argsort(orientation[:, 0])
    if [source.shape[i] for i in axes] != image_meta["shape"]:
        raise ValueError("参考标签与影像尺寸不匹配")
    # Decode bounded slabs in native file order. Labels must match exactly before
    # conversion, including when the NIfTI header specifies intensity scaling.
    allowed = np.zeros(65536, dtype=bool)
    allowed[[int(k) for k in task["labels"]]] = True
    native = np.empty(source.shape, dtype=np.uint16, order="F")
    depth = max(1, 1024**2 // (source.shape[0] * source.shape[1]))
    for start in range(0, source.shape[2], depth):
        block = np.s_[:, :, start:start + depth]
        values = np.asanyarray(source.dataobj[block])
        if not np.isfinite(values).all() or values.min() < 0 or values.max() > 65535:
            raise ValueError("参考图包含超出范围的类别编号")
        converted = values.astype(np.uint16, copy=False)
        if not np.array_equal(values, converted) or not allowed[converted].all():
            raise ValueError("参考图包含非整数或未声明的类别编号")
        native[block] = converted
    labels = nib.orientations.apply_orientation(native, orientation)
    # Store the verified grid separately from the image-only inference archive.
    result = nib.Nifti2Image(labels, np.asarray(image_meta["canonical_affine"]))
    result.header.set_xyzt_units("mm")
    output = staging / "verified-reference.nii.gz"
    nib.save(result, output)
    return output


def _legacy_spec(conn, settings, task):
    tid = task["task_id"]
    if datasets.spec_file(settings, tid) or conn.execute("SELECT 1 FROM dataset_specs WHERE id=?", (tid,)).fetchone():
        return
    ids = sorted(int(i) for i in task["labels"])
    ds = {"name":task["name"], "label_names":task["labels"], "allowed_label_values":ids,
          "modality":task["modality"], "license":task["license"], "url":task["source"]}
    spec = {**datasets.SPEC_DEFAULTS, "id":tid, "format":"nifti_folder", "dataset":ds,
            "plane":task["plane"], "training_target":{"id":tid, "name":task["name"], "foreground_labels":ids[1:]}}
    conn.execute("INSERT OR IGNORE INTO dataset_specs(id,spec_json,registered_by,registered_at) VALUES(?,?,?,?)",
                 (tid,json.dumps(spec,ensure_ascii=False),"review_registry",db.now_iso()))


def _upload_name(file):
    name = Path(str(getattr(file, "filename", "")).replace("\\", "/")).name
    if not name.lower().endswith((".nii",".nii.gz")):
        raise ServiceError(422,"请选择 .nii 或 .nii.gz 影像")
    return name, ".nii.gz" if name.lower().endswith(".nii.gz") else ".nii"


def register(file, task, conn, settings, *, reference=None, sample_name=None, request_id=None, age_months=None):
    name, suffix = _upload_name(file)
    display_name = sample_name or name[:160]
    case_id = "target_" + uuid4().hex[:20]
    tid = task["task_id"]
    cases = settings.data_dir / "derived" / tid / "cases"
    raw = settings.data_dir / "raw" / tid / "targets"
    cases.mkdir(parents=True, exist_ok=True)
    raw.mkdir(parents=True, exist_ok=True)
    data_path, original = cases / (case_id + ".npz"), raw / (case_id + suffix)
    ref_path = settings.data_dir / "evaluation" / tid / (case_id + ".nii.gz")
    with tempfile.TemporaryDirectory(dir=settings.data_dir) as folder:
        staging = Path(folder)
        upload = staging / ("source"+suffix)
        digest = _copy_limited(file.file, upload)
        label_name, label_digest, verified_ref = "", None, None
        if reference is not None:
            label_name, label_suffix = _upload_name(reference)
            label_input = staging / ("label" + label_suffix)
            label_digest = _copy_limited(reference.file, label_input)
        if request_id is not None:
            identity = ["import_sample", tid, display_name, name, digest, label_name, label_digest]
            if age_months is not None:
                identity.extend(["T1", age_months])
            sig = ws.signature(identity)
            existing = ws.replay(conn, request_id, sig)
            if existing:
                return existing
        try:
            arr, meta = _read(upload, staging / "unpacked.nii", name[:160])
            if reference is not None:
                verified_ref = _prepare_reference(label_input, staging, meta, task)
        except ServiceError:
            raise
        except Exception as exc:
            raise ServiceError(422, f"NIfTI 读取失败：{exc}") from exc
        meta.update(case_id=case_id, dataset_id=tid, task_id=tid, modality=task["modality"], series=task["series"],
                    series_source="user_selected_task", channels=[task["series"]], plane=task["plane"], sha256=digest,
                    has_reference=verified_ref is not None, subject_id=None, original_file=str(original.relative_to(settings.data_dir)))
        if task.get("private"):
            meta.update(private=True, sample_name=display_name, reference_sha256=label_digest)
        staged_npz = staging / "case.npz"
        np.savez_compressed(staged_npz, image=arr, meta=json.dumps(meta, ensure_ascii=False))
        outputs = [(upload, original), (staged_npz, data_path)]
        if verified_ref is not None:
            ref_path.parent.mkdir(parents=True, exist_ok=True)
            outputs.append((verified_ref, ref_path))
        published = []
        try:
            with ws.write(conn):
                if request_id is not None:
                    existing = ws.replay(conn, request_id, sig)
                    if existing:
                        return existing
                if not task.get("private"):
                    _legacy_spec(conn,settings,task)
                conn.execute("INSERT INTO cases(case_id,image_file,label_file,split,modality,shape_json,spacing_json,"
                             "orig_axcodes,canon_axcodes,affine_json,p_low,p_high,created_at,dataset_id)"
                             " VALUES(?,?,?,'eval',?,?,?,?,?,?,?,?,?,?)",
                             (case_id,display_name,label_name[:160],task["modality"],json.dumps(meta["shape"]),json.dumps(meta["spacing_mm"]),
                              "".join(meta["orig_axcodes"]),"".join(meta["canonical_axcodes"]),json.dumps(meta["canonical_affine"]),
                              meta["p_low"],meta["p_high"],db.now_iso(),tid))
                if age_months is not None:
                    conn.execute("INSERT INTO imaging_infant_samples(case_id,age_months,sequence) VALUES(?,?,'T1')",
                                 (case_id, age_months))
                if not task.get("private"):
                    h,w = slice_shape(arr.shape,task["plane"])
                    conn.executemany("INSERT INTO slices(case_id,plane,slice_index,height,width,fg_area_px,anterior_px,"
                                     "posterior_px,qualifies,is_target) VALUES(?,?,?,?,?,0,0,0,0,0)",
                                     ((case_id,task["plane"],i,h,w) for i in range(n_slices(arr.shape,task["plane"]))))
                for staged, final in outputs:
                    os.replace(staged, final)
                    published.append(final)
                if request_id is not None:
                    ws.record(conn, request_id, sig, meta)
        except Exception:
            for final in published:
                final.unlink(missing_ok=True)
            raise
    return meta
