"""Local, explicitly configured frozen models. Inference never downloads weights."""
import hashlib
import json
import os
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

import nibabel as nib
import numpy as np

from .. import bi_jros
from ..model_runtime import _LOCK
from ..services import ServiceError
from . import msd_v2, oasis_nnunet

MSD = {"nnunet_v1_heart":"Task002_Heart", "nnunet_v1_lung":"Task006_Lung",
       "nnunet_v1_hippocampus":"Task004_Hippocampus"}
TOTAL = {"totalsegmentator_ct":"Dataset297_TotalSegmentator_total_3mm_1559subj",
         "totalsegmentator_mri":"Dataset852_TotalSegMRI_total_3mm_1088subj"}
TOTAL_DIGESTS = {
    "totalsegmentator_ct":("1e38e40356adc2706a662e365405a97f862d62a7da65f6bf81d025aee1b979ac",
                           "d1cb3c15f53dc36fdb618e0f9082573d1f50b74a9b5fa73094ac8680845839f1",
                           "e804e08ad8912e3a6f541741c8c78799d75acbd3f4f3f18ff5f211bbd3da961a"),
    "totalsegmentator_mri":("8357596afa397d8ac128cf7121b5cc882a140f47d6b7d8740b01a9d18c037d8d",
                            "7aecce88df8c6d25164a7c9995868cc82bbee03942e9be165f6a658def9984c1",
                            "bffca65d47dba5c992162f1d2d06cb6f6f3e1b5b433162c034f5d5c834fc9e05")
}
AMOS = {1:"spleen", 2:"kidney_right", 3:"kidney_left", 4:"gallbladder", 5:"esophagus", 6:"liver", 7:"stomach",
        8:"aorta",9:"inferior_vena_cava",10:"pancreas",11:"adrenal_gland_right",12:"adrenal_gland_left",
        13:"duodenum",14:"urinary_bladder"}
WORKER = Path(__file__).with_name("worker.py")


def _paths(method):
    if method == oasis_nnunet.METHOD:
        _,folder,files,_ = oasis_nnunet.read_release()
        return Path(os.environ.get(oasis_nnunet.RUNTIME_ENV,"__missing__")),folder,files
    if method in msd_v2.RELEASES:
        folder,files = msd_v2.model_files(os.environ.get("ZSYY_NNUNETV2_WEIGHTS","__missing__"),method)
        return Path(os.environ.get("ZSYY_NNUNETV2_PYTHON","__missing__")),folder,files
    if method in MSD:
        root = Path(os.environ.get("ZSYY_NNUNET_WEIGHTS","__missing__"))
        folder = root / "3d_fullres" / MSD[method] / "nnUNetTrainerV2__nnUNetPlansv2.1"
        files = [folder / "fold_0" / "model_final_checkpoint.model", folder / "fold_0" / "model_final_checkpoint.model.pkl",
                 folder / "plans.pkl"]
        return Path(os.environ.get("ZSYY_NNUNET_PYTHON","__missing__")), folder, files
    root = Path(os.environ.get("ZSYY_TOTALSEG_WEIGHTS","__missing__"))
    folder = root / TOTAL[method]
    trainer = "nnUNetTrainer_4000epochs_NoMirroring" if method.endswith("_ct") else "nnUNetTrainer_2000epochs_NoMirroring"
    model = folder / (trainer+"__nnUNetPlans__3d_fullres")
    return Path(os.environ.get("ZSYY_TOTALSEG_PYTHON","__missing__")),folder,[model / "fold_0" / "checkpoint_final.pth",
                                                                            model / "plans.json", model / "dataset.json"]


@lru_cache(maxsize=8)
def _probe(executable, method_family, executable_mtime):
    modules = {
        "nnunet":"import nnunet.inference.predict, torch; assert torch.cuda.is_available(), 'CUDA unavailable'",
        "nnunetv2":"from nnunetv2.inference.predict_from_raw_data import nnUNetPredictor; import safetensors",
        "total":"from totalsegmentator.python_api import totalsegmentator"
    }[method_family]
    try:
        proc = subprocess.run([str(executable),"-c",modules],capture_output=True,timeout=35,
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if proc.returncode:
            lines = proc.stderr.decode(errors="replace").strip().splitlines()
            return "推理环境未就绪：" + (lines[-1][:150] if lines else "依赖或 GPU 不可用")
    except (OSError,subprocess.TimeoutExpired):
        return "推理环境启动失败或超时"
    return None


def availability(method, shape, affine):
    if method == oasis_nnunet.METHOD:
        return oasis_nnunet.availability(shape,affine)
    if method == "brbs_direct":
        from . import brbs
        return brbs.availability(shape,affine)
    if method == "monai_spleen_ct":
        from . import monai_spleen
        return monai_spleen.availability(shape,affine)
    affine = np.asarray(affine)
    if method in ("bi_jros_direct", "bi_jros_native_scores"):
        if tuple(shape) != (160,192,224) or not np.allclose(affine[:3,:3],np.eye(3),atol=1e-3):
            return "仅验证 OASIS 160×192×224、RAS 1 mm 正交网格"
        return None if bi_jros.status()["configured"] else "尚未配置 Bi-JROS 源码、Python 和权重"
    py,folder,files = _paths(method)
    if not py.is_file():
        key = "ZSYY_NNUNETV2_PYTHON" if method in msd_v2.RELEASES else "ZSYY_NNUNET_PYTHON" if method in MSD else "ZSYY_TOTALSEG_PYTHON"
        return "尚未配置 " + key
    if not all(p.is_file() for p in files):
        return "缺少完整的冻结权重、计划或标签元数据：" + folder.name
    if method in MSD or method in msd_v2.RELEASES:
        direction = affine[:3,:3] / nib.affines.voxel_sizes(affine)
        if not np.allclose(direction.T @ direction,np.eye(3),atol=1e-4):
            return "该 SimpleITK 模型需要正交方向余弦，当前 affine 含剪切"
    digests = msd_v2.RELEASES[method][4:] if method in msd_v2.RELEASES else TOTAL_DIGESTS.get(method,())
    for path,expected in zip(files,digests):
        if _file_digest(path,path.stat().st_size,path.stat().st_mtime_ns) != expected:
            return "发布文件 SHA256 校验失败：" + path.name
    family = "nnunetv2" if method in msd_v2.RELEASES else "nnunet" if method in MSD else "total"
    return _probe(str(py),family,py.stat().st_mtime_ns)


def target_ids(method, task):
    if method == "monai_spleen_ct" or task.get("source_structures"):
        return [1]
    if method in TOTAL and not task.get("derived_from"):
        return list(AMOS)
    return sorted(int(i) for i in task["labels"] if int(i))


@lru_cache(maxsize=32)
def _file_digest(path, size, mtime):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def remap_amos(arr, source_ids, derived_from=None):
    if arr.dtype.kind not in "iu" or arr.min() < 0 or arr.max() > max(source_ids.values()):
        raise ServiceError(503,"模型输出含未定义的 TotalSegmentator 原生类别")
    remap = np.zeros(max(source_ids.values())+1,dtype=np.uint8)
    for value,name in AMOS.items():
        remap[source_ids[name]] = value
    mapped = remap[arr]
    return np.isin(mapped,derived_from["1"]).astype(np.uint8) if derived_from else mapped


def predict(case, task, method):
    if method == oasis_nnunet.METHOD:
        if (task.get("task_id") != "oasis_local" or task.get("label_schema_id") != "oasis_local_v1"
                or {int(v) for v in task["labels"]} != set(oasis_nnunet.NATIVE_IDS)):
            raise ServiceError(422,"该 nnU-Net 模型仅用于 OASIS 本地 13 类协议")
        reason = oasis_nnunet.availability(case.image.shape,case.meta["canonical_affine"])
        if reason:
            raise ServiceError(409,reason)
    if method == "brbs_direct":
        from . import brbs
        if (task.get("task_id") != "oasis_local" or task.get("label_schema_id") != "oasis_local_v1"
                or set(map(int, task["labels"])) != set(brbs.LABELS)):
            raise ServiceError(422, "该 BRBS 权重仅适配 OASIS 本地 13 类协议")
        return brbs.predict(case)
    if method == "monai_spleen_ct":
        from . import monai_spleen
        return monai_spleen.predict(case)
    if method in ("bi_jros_direct", "bi_jros_native_scores"):
        volume,meta = bi_jros.predict(case.image, native_scores=method == "bi_jros_native_scores")
        meta["family"] = "few_shot"
        meta["weight_origin"] = ("作者发布的 Step1 权重" if meta.get("checkpoint_sha256") ==
                                 "139d6eacdc6b6e6dab1ee3ac5c45b83f0cf2990e3927be825635f8d21f2f3ce7"
                                 else "本地配置，来源待核验")
        return volume,meta
    py,folder,files = _paths(method)
    if not _LOCK.acquire(blocking=False):
        raise ServiceError(409, "模型正在处理另一项任务")
    try:
        with tempfile.TemporaryDirectory(prefix="zsy-inference-") as tmp:
            work = Path(tmp)
            affine = np.array(case.meta["canonical_affine"])
            native_affine = np.asarray(case.meta["orig_affine"])
            native_order = nib.orientations.io_orientation(native_affine)
            inverse_order = nib.orientations.ornt_transform(nib.orientations.axcodes2ornt(("R","A","S")),native_order)
            native_arr = nib.orientations.apply_orientation(case.image,inverse_order)
            nib.save(nib.Nifti1Image(native_arr,native_affine),work/"target.nii")
            env = os.environ.copy()
            env.update(TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD="1", TOTALSEG_HOME_DIR=str(work/"total_home"),
                       TOTALSEG_WEIGHTS_PATH=str(folder.parent), nnUNet_compile="false", OMP_NUM_THREADS="4")
            try:
                proc = subprocess.run([str(py),str(WORKER),method,str(folder),tmp],env=env,
                                      capture_output=True,timeout=1800,
                                      creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            except (OSError,subprocess.TimeoutExpired) as exc:
                raise ServiceError(503,"冻结模型执行失败或超时") from exc
            if proc.returncode:
                detail = (proc.stderr or proc.stdout).decode("utf-8",errors="replace").strip().splitlines()
                raise ServiceError(503,"冻结模型推理失败：" + (detail[-1][-400:] if detail else str(proc.returncode)))
            output = nib.as_closest_canonical(nib.load(work/"result.nii.gz"))
            if output.shape != case.image.shape or not np.allclose(output.affine,affine,atol=2e-3,rtol=0):
                raise ServiceError(503,"模型结果未回到原图网格")
            arr = np.asanyarray(output.dataobj)
            metadata = json.loads((work/"receipt.json").read_text(encoding="utf-8"))
            if method == oasis_nnunet.METHOD:
                try:
                    arr = oasis_nnunet.remap(arr,metadata["native_by_network"])
                except ValueError as exc:
                    raise ServiceError(503,str(exc)) from exc
            elif task.get("source_structures") and method in TOTAL:
                names = task["source_structures"]
                arr = np.isin(arr,[metadata["source_label_ids"][name] for name in names]).astype(np.uint8)
                metadata["foreground_structures"] = names
            elif method in TOTAL:
                arr = remap_amos(arr,metadata["source_label_ids"],task.get("derived_from"))
            if not np.isin(arr,[0,*target_ids(method,task)]).all():
                raise ServiceError(503,"模型输出包含未声明原生标签")
            source = (metadata["model_source"] if method == oasis_nnunet.METHOD else
                      msd_v2.source(method) if method in msd_v2.RELEASES else
                      "https://zenodo.org/records/4003545" if method in MSD else
                      "https://github.com/wasserth/TotalSegmentator/releases")
            metadata.update(checkpoint_sha256=_file_digest(files[0],files[0].stat().st_size,files[0].stat().st_mtime_ns),
                            method_id=method,weights_source=source,
                            missing_target_ids=sorted(set(map(int,task["labels"]))-{0}-set(target_ids(method,task))))
            return arr,metadata
    finally:
        _LOCK.release()

