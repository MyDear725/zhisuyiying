"""Frozen four-age MedSAM2 + 3D adapter + BI-JROS infant T1 inference."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from contextlib import closing
from functools import lru_cache
from pathlib import Path

import nibabel as nib
import numpy as np

from .. import db
from ..model_runtime import _LOCK
from ..services import ServiceError
from .brbs import digest

METHOD = "ours_medsam2_bijros"
NAME = "Ours · MedSAM2 + 3D Adapter + BI-JROS"
AGES = ((6, 12, "06-12M"), (13, 16, "13-16M"), (17, 20, "17-20M"), (21, 24, "21-24M"))
CHECKPOINTS = {
    "06-12M": "b776b7040b899a94adf9d3a2262dc38f4c57ab2d032e108648303eb0a9dae064",
    "13-16M": "8fef2bde6dba336862f008e12032f0a386900c7495e1d297451ee79eb867598b",
    "17-20M": "368efc26e58d92a7157d1a4cead8275260e7bb03b2f18ecf12ba4a75b8a9f02e",
    "21-24M": "5d2135b6807669f26c70632b18c50e1b388c81f2f8ae54174e6405e2aa713cf8",
}
ENCODER_SHA256 = "c92743b99f00d078bf32a3afcc38aaa9faf1c1692dffe3eaa7a90938c1991060"
REGIONS = ("胼胝体", "扣带结构", "基底节区及周围结构", "脑干", "额叶", "中央旁小叶", "顶叶",
           "颞叶", "海马及周围结构", "岛叶", "枕叶", "小脑", "梭状回")
LABELS = {str(i): side + region for i, (region, side) in enumerate(
    ((region, side) for region in REGIONS for side in ("左侧", "右侧")), start=1)}
WORKER = Path(__file__).with_name("ours_worker.py")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def supports(task):
    labels = dict(task["labels"])
    background = labels.pop("0", "")
    return (task.get("private") and task["modality"] == "MRI" and task["protocol"] == "exclusive"
            and background.lower() in ("背景", "background") and labels == LABELS)


def age_group(months):
    if type(months) is int:
        return next((group for lo, hi, group in AGES if lo <= months <= hi), None)
    return None


def _sample(settings, case):
    sample = sample_index(settings, case.meta["dataset_id"]).get(case.case_id)
    return sample if isinstance(sample, dict) else {}


def sample_index(settings, tid, conn=None):
    """Merge the legacy, read-only hospital manifest with transactional web imports."""
    if conn is None and getattr(settings, "db_path", None) is not None:
        with closing(db.connect(settings.db_path)) as local:
            return sample_index(settings, tid, local)
    samples = {}
    path = settings.data_dir / "private_datasets" / tid / "samples.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if data["schema_version"] == 1 and data["task_id"] == tid and isinstance(data["samples"], dict):
            samples = data["samples"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    if conn is not None:
        for case_id, months, sequence in conn.execute(
            """SELECT p.case_id,p.age_months,p.sequence FROM imaging_infant_samples p
               JOIN cases c ON c.case_id=p.case_id WHERE c.dataset_id=?""", (tid,)
        ):
            samples[case_id] = dict(age_months=months, sequence=sequence, weight_group=age_group(months),
                                    training_overlap="unverified")
    return samples


def _paths():
    return (Path(os.environ.get("ZSYY_OURS_PYTHON") or os.environ.get("ZSYY_MODEL_PYTHON") or sys.executable),
            Path(os.environ.get("ZSYY_OURS_PACKAGE") or "__missing__"))


def _native(settings, case):
    folder = settings.data_dir / "raw" / case.meta["dataset_id"] / "targets"
    for suffix in (".nii.gz", ".nii"):
        path = folder / (case.case_id + suffix)
        if path.is_file():
            return path
    return None


@lru_cache(maxsize=4)
def _probe(python, package, python_mtime, source_mtime):
    try:
        result = subprocess.run([python, str(WORKER), "probe", package], capture_output=True,
                                timeout=45, creationflags=NO_WINDOW)
        if result.returncode == 0:
            return None
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "Ours 推理环境未就绪，请核对 Python、PyTorch 与模型包依赖"


def availability(case, settings):
    sample = _sample(settings, case)
    group = age_group(sample.get("age_months"))
    if group is None:
        return "Ours 需要已核实的 6–24 月整数月龄"
    if sample.get("sequence") != "T1":
        return "Ours 需要已核实的 T1 MRI 序列"
    python, package = _paths()
    if not python.is_file() or not (package / "infer.py").is_file():
        return "请配置本地 Ours 模型包 ZSYY_OURS_PACKAGE 和推理 Python"
    expected = [(package / "weights/MedSAM2_latest.pt", ENCODER_SHA256),
                (package / "weights" / group / "epoch_0200.pt", CHECKPOINTS[group])]
    if any(not path.is_file() or digest(path) != sha for path, sha in expected):
        return f"Ours 基座或 {group} 权重缺失或 SHA-256 校验失败"
    path = _native(settings, case)
    if path is None or digest(path) != case.meta.get("sha256"):
        return "原始 T1 文件缺失或 SHA-256 校验失败"
    return _probe(str(python.resolve()), str(package.resolve()), python.stat().st_mtime_ns,
                  (package / "infer.py").stat().st_mtime_ns)


def run_update_worker(command, group, original, work):
    if command not in ("adapt", "export"):
        raise ValueError(command)
    python, package = _paths()
    if not _LOCK.acquire(blocking=False):
        raise ServiceError(409, "模型正在处理另一项任务，请稍后重试")
    try:
        proc = subprocess.run([str(python), str(WORKER), command, str(package.resolve()), group,
                               str(original), str(work)], capture_output=True, timeout=900, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ServiceError(503, "Ours 微调或导出超时，请检查模型运行环境") from exc
    finally:
        _LOCK.release()
    if proc.returncode:
        if b"FloatingPointError" in proc.stdout:
            raise ServiceError(409, "本轮未通过训练损失或历史样本检查，未发布新权重")
        raise ServiceError(503, "Ours 微调或导出失败，请核对运行环境、显存和标注网格")


def predict(case, settings, *, update=None):
    reason = availability(case, settings)
    if reason:
        raise ServiceError(409, reason)
    if not _LOCK.acquire(blocking=False):
        raise ServiceError(409, "模型正在处理另一项任务")
    try:
        python, package = _paths()
        sample = _sample(settings, case)
        group = age_group(sample["age_months"])
        original = _native(settings, case)
        with tempfile.TemporaryDirectory(prefix="zsy-ours-") as temp:
            work = Path(temp)
            if update is not None:
                if (update["age_group"] != group or update["task_id"] != case.meta["dataset_id"]
                        or update["base_sha"] != CHECKPOINTS[group]
                        or hashlib.sha256(update["head"]).hexdigest() != update["head_sha"]):
                    raise ServiceError(409, "微调权重与当前影像或基座不匹配")
                (work / "head.npz").write_bytes(update["head"])
            try:
                proc = subprocess.run([str(python), str(WORKER), "predict", str(package.resolve()), group,
                                       str(original), str(work)], capture_output=True, timeout=900,
                                      creationflags=NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ServiceError(503, "Ours 工作进程启动失败或推理超时") from exc
            if proc.returncode:
                # The worker emits a short cause without private filenames or checkpoint metadata.
                cause = proc.stdout.decode("utf-8", errors="replace").strip().splitlines()
                raise ServiceError(503, "Ours 推理失败" + ("：" + cause[-1][:160] if cause else ""))
            native = nib.load(work / "prediction.nii.gz")
            canonical = nib.as_closest_canonical(native)
            volume = np.asarray(canonical.dataobj)
            scale = {"meter":1000.0, "micron":0.001}.get(native.header.get_xyzt_units()[0], 1.0)
            affine_mm = canonical.affine.copy()
            affine_mm[:3] *= scale
            if (volume.shape != case.image.shape or volume.dtype != np.uint8 or volume.max() > 26
                    or not np.allclose(affine_mm, case.meta["canonical_affine"], rtol=0, atol=1e-4)):
                raise ServiceError(503, "Ours 输出与平台影像网格或标签不匹配")
            meta = json.loads((work / "receipt.json").read_text(encoding="utf-8"))
            if update is not None:
                if meta.get("head_sha256") != update["head_sha"]:
                    raise ServiceError(503, "推理进程未确认加载本轮权重")
                meta.update(learning_round=update["id"], generation=update["generation"],
                            weights_source="Ours · 医生精修后第 " + str(update["generation"]) + " 轮",
                            fine_tuned=True)
        overlap = sample.get("training_overlap")
        meta.update(age_months=sample["age_months"], age_group=group, checkpoint_sha256=CHECKPOINTS[group],
                    encoder_sha256=ENCODER_SHA256, label_values=list(range(27)),
                    training_overlap=overlap if overlap in ("reference_seen", "unlabelled_seen") else "unverified",
                    reference_label_used_at_inference=False, training_used=update is not None,
                    current_case_used_for_update=False)
        return volume, meta
    finally:
        _LOCK.release()
