"""MONAI's frozen spleen CT U-Net, with the released physical preprocessing and inverse."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

import nibabel as nib
import numpy as np


METHOD = "monai_spleen_ct"
MODEL_SHA256 = "502c312893994ec071a85c4f2e7d83a43f7789969faa73dae62f1291177f50fe"
REVISION = "8c4da75225ff7cb30292729dd704cceccae5413c"
SOURCE = "https://huggingface.co/MONAI/spleen_ct_segmentation/tree/" + REVISION
WEIGHTS_ENV = "ZSYY_MONAI_SPLEEN_WEIGHTS"
PYTHON_ENV = "ZSYY_MONAI_PYTHON"


def _paths():
    return Path(os.environ.get(PYTHON_ENV, "")), Path(os.environ.get(WEIGHTS_ENV, ""))


@lru_cache(maxsize=4)
def _weight_digest(path, size, timestamp):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@lru_cache(maxsize=4)
def _probe(executable, timestamp):
    try:
        proc = subprocess.run(
            [
                str(executable),
                "-c",
                "from importlib.util import find_spec; "
                "assert all(find_spec(p) for p in ('torch','monai','nibabel'))",
            ],
            capture_output=True,
            timeout=12,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return None if proc.returncode == 0 else "推理环境缺少 MONAI、PyTorch 或 nibabel"
    except (OSError, subprocess.TimeoutExpired):
        return "MONAI 推理环境无法启动"


def availability(shape, affine):
    if len(shape) != 3 or min(shape) <= 0:
        return "需要单序列三维 CT"
    grid = np.asarray(affine)
    if grid.shape != (4, 4) or not np.isfinite(grid).all() or abs(np.linalg.det(grid[:3, :3])) < 1e-12:
        return "缺少可逆的原图空间变换"
    executable, weights = _paths()
    if not executable.is_file():
        return "尚未配置 " + PYTHON_ENV
    if not weights.is_file():
        return "尚未配置 " + WEIGHTS_ENV
    stat = weights.stat()
    if _weight_digest(weights, stat.st_size, stat.st_mtime_ns) != MODEL_SHA256:
        return "MONAI 脾脏权重 SHA-256 不匹配"
    return _probe(executable, executable.stat().st_mtime_ns)


def predict(case):
    """Return a RAS-native integer label volume. Only AMOS spleen (1) is covered."""
    from ..model_runtime import _LOCK
    from ..services import ServiceError

    native_grid = np.asarray(case.meta["canonical_affine"])
    problem = availability(case.image.shape, native_grid)
    if problem:
        raise ServiceError(409, problem)
    executable, weights = _paths()
    if not _LOCK.acquire(blocking=False):
        raise ServiceError(409, "模型正在处理另一项任务")
    try:
        with tempfile.TemporaryDirectory(prefix="zsy-spleen-") as name:
            work = Path(name)
            nib.save(
                nib.Nifti1Image(np.asarray(case.image, np.float32), native_grid), work / "target.nii"
            )
            try:
                proc = subprocess.run(
                    [str(executable), __file__, str(weights), str(work)],
                    capture_output=True,
                    timeout=1800,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ServiceError(503, "MONAI 脾脏推理环境未完成运行") from exc
            if proc.returncode:
                details = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
                raise ServiceError(
                    503,
                    "MONAI 脾脏推理失败：" + (details[-1][:300] if details else str(proc.returncode)),
                )
            output = nib.load(work / "result.nii", mmap=False)
            labels = np.asarray(output.dataobj)
            if (
                labels.shape != case.image.shape
                or not np.allclose(output.affine, native_grid, atol=2e-3, rtol=0)
                or labels.dtype != np.uint8
                or not np.isin(labels, [0, 1]).all()
            ):
                raise ServiceError(503, "MONAI 输出的网格或类别无效")
            return labels, json.loads((work / "receipt.json").read_text(encoding="utf-8"))
    finally:
        _LOCK.release()


def _worker(weights, work):
    import torch
    import monai
    from monai.inferers import sliding_window_inference
    from monai.networks.nets import UNet
    from monai.transforms import (
        Compose,
        LoadImaged,
        EnsureChannelFirstd,
        Orientationd,
        Spacingd,
        ScaleIntensityRanged,
        EnsureTyped,
        Invertd,
    )

    torch.set_num_threads(min(4, torch.get_num_threads()))
    device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
    network = UNet(
        spatial_dims=3,
        in_channels=1,
        out_channels=2,
        channels=(16, 32, 64, 128, 256),
        strides=(2, 2, 2, 2),
        num_res_units=2,
        norm="batch",
    )
    with weights.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != MODEL_SHA256:
            raise ValueError("published model digest mismatch")
        stream.seek(0)
        network.load_state_dict(torch.load(stream, map_location="cpu", weights_only=True), strict=True)
    network = network.to(device).eval()
    prep = Compose(
        [
            LoadImaged(keys="image"),
            EnsureChannelFirstd(keys="image"),
            Orientationd(keys="image", axcodes="RAS"),
            Spacingd(keys="image", pixdim=(1.5, 1.5, 2.0), mode="bilinear"),
            ScaleIntensityRanged(keys="image", a_min=-57, a_max=164, b_min=0, b_max=1, clip=True),
            EnsureTyped(keys="image"),
        ]
    )
    data = prep({"image": str(work / "target.nii")})
    grid = data["image"]
    with torch.inference_mode():
        logits = sliding_window_inference(
            grid.unsqueeze(0),
            (96, 96, 96),
            1,
            network,
            overlap=0.5,
            mode="constant",
            sw_device=device,
            device=torch.device("cpu"),
        )
        data["pred"] = torch.softmax(logits[0], dim=0)
        original = Invertd(
            keys="pred", transform=prep, orig_keys="image", nearest_interp=False, to_tensor=True
        )(data)["pred"]
        labels = torch.argmax(original, dim=0).to(torch.uint8).numpy()
    source = nib.load(work / "target.nii")
    inverse_affine = original.affine.detach().cpu().numpy()
    if source.shape != labels.shape or not np.allclose(
        inverse_affine, source.affine, atol=2e-3, rtol=0
    ):
        raise RuntimeError("native inverse grid verification failed")
    nib.save(nib.Nifti1Image(labels, inverse_affine), work / "result.nii")
    receipt = {
        "method_id": METHOD,
        "method_family": "supervised",
        "framework": "MONAI " + monai.__version__,
        "network": "3D residual U-Net",
        "bundle_version": "0.6.1",
        "checkpoint_sha256": MODEL_SHA256,
        "weights_source": SOURCE,
        "dataset": "Medical Segmentation Decathlon Task09 Spleen",
        "target_ids": [1],
        "output_mapping": {"1": "AMOS spleen"},
        "device": str(device),
        "run_mode": "fresh",
        "canonical_shape": list(source.shape),
        "native_spacing_mm": list(map(float, source.header.get_zooms())),
        "network_shape": list(grid.shape[1:]),
        "network_spacing_mm": [1.5, 1.5, 2.0],
        "network_axis_order": "RAS",
        "network_affine": grid.affine.detach().cpu().numpy().tolist(),
        "intensity_window_hu": [-57, 164],
        "patch_size": [96, 96, 96],
        "overlap": 0.5,
        "sw_batch_size": 1,
        "padding": "zero padding to at least ROI size, removed before inverse",
        "fusion": "uniform sliding-window logits, softmax, trilinear native-grid probability inverse, argmax",
        "input_interpolation": "trilinear",
        "inverse_affine_verified": True,
        "precision": "float32",
    }
    (work / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")


if __name__ == "__main__":
    _worker(Path(sys.argv[1]), Path(sys.argv[2]))
