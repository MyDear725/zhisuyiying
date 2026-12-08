"""Operator-supplied nnU-Net v2 release for the project's OASIS Testseg label protocol."""

import hashlib
import json
import os
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np


METHOD = "nnunet_v2_oasis"
NATIVE_IDS = (0, 1, 11, 22, 33, 44, 46, 47, 48, 49, 50, 51, 52, 55)
MANIFEST_ENV = "ZSYY_OASIS_NNUNET_MANIFEST"
PIN_ENV = "ZSYY_OASIS_NNUNET_MANIFEST_SHA256"
RUNTIME_ENV = "ZSYY_NNUNETV2_PYTHON"


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@lru_cache(maxsize=16)
def _cached_hash(path, size, mtime):
    return _digest(path)


def _sha(path):
    stat = path.stat()
    return _cached_hash(path, stat.st_size, stat.st_mtime_ns)


def _object(path):
    obj = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(obj, dict):
        raise ValueError("模型配置须为 JSON 对象")
    return obj


def read_release():
    manifest = Path(os.environ.get(MANIFEST_ENV, ""))
    if not manifest.is_file():
        raise ValueError("缺少匹配 OASIS 本地 13 类协议的 nnU-Net v2 权重及发布清单")
    pin = os.environ.get(PIN_ENV, "").lower()
    if not re.fullmatch("[0-9a-f]{64}", pin) or _sha(manifest) != pin:
        raise ValueError("OASIS 发布清单未固定，或 SHA-256 与核实记录不符")
    release = _object(manifest)
    if (
        release.get("task_id") != "oasis_local"
        or release.get("label_schema_id") != "oasis_local_v1"
        or not isinstance(release.get("model_source"), str)
        or not release["model_source"].strip()
        or not isinstance(release.get("mapping_source"), str)
        or not release["mapping_source"].strip()
    ):
        raise ValueError("清单缺少匹配的 OASIS 标签协议或可核对的模型及映射来源")
    fold = release.get("fold")
    if type(fold) is not int or fold < 0:
        raise ValueError("须登记训练导出的整数 fold")
    folder = manifest.parent
    names = (f"fold_{fold}/checkpoint_final.pth", "plans.json", "dataset.json")
    files = [folder / name for name in names]
    if not all(path.is_file() for path in files):
        raise ValueError("缺少完整的 OASIS checkpoint_final.pth、plans.json 或 dataset.json")
    for name, path in zip(names, files):
        expected = release.get("sha256", {}).get(name)
        if not isinstance(expected, str) or expected.lower() != _sha(path):
            raise ValueError("OASIS 发布文件 SHA-256 不匹配：" + name)
    plans, ds = (_object(path) for path in files[1:])
    training_name = release.get("training_dataset")
    if (
        not isinstance(training_name, str)
        or not training_name.strip()
        or plans.get("dataset_name") != training_name
        or "3d_fullres" not in plans.get("configurations", {})
    ):
        raise ValueError("训练计划中的数据集或 3d_fullres 配置与登记的发布不符")
    channels = ds.get("channel_names", {})
    if set(channels) != {"0"} or str(channels["0"]).upper() not in {"T1", "T1W", "T1 MRI", "MRI", "MR"}:
        raise ValueError("该模型的输入协议须为单通道 OASIS 脑 MRI")
    network_labels = ds.get("labels", {})
    rows = release.get("labels", [])
    if (
        not isinstance(rows, list)
        or len(rows) != len(NATIVE_IDS)
        or not isinstance(network_labels, dict)
        or any(type(v) is not int for v in network_labels.values())
    ):
        raise ValueError("需要背景及 13 个互斥训练标签的完整逐类映射")
    slots = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("OASIS 逐类映射格式无效")
        idx, native, name = row.get("network_id"), row.get("native_id"), row.get("training_label")
        if (
            type(idx) is not int
            or type(native) is not int
            or not isinstance(name, str)
            or name not in network_labels
            or network_labels[name] != idx
            or idx in slots
        ):
            raise ValueError("逐类映射与训练标签名称或输出索引不匹配")
        slots[idx] = native
    if (
        len(network_labels) != len(NATIVE_IDS)
        or set(slots) != set(range(len(NATIVE_IDS)))
        or set(slots.values()) != set(NATIVE_IDS)
        or slots[0] != 0
        or network_labels.get("background") != 0
    ):
        raise ValueError("网络输出须与 OASIS 本地原生编号逐一对应，背景保持 0")
    return release, folder, files, tuple(slots[i] for i in range(len(slots)))


def check_checkpoint_metadata(checkpoint, release, plans, dataset):
    init = checkpoint.get("init_args") or {}
    trained_ds = init.get("dataset_json") or {}
    trained_plans = init.get("plans") or {}
    if (
        init.get("configuration") != "3d_fullres"
        or init.get("fold") != release["fold"]
        or trained_plans.get("dataset_name") != release["training_dataset"]
        or trained_ds.get("labels") != dataset["labels"]
        or trained_ds.get("channel_names") != dataset["channel_names"]
        or trained_plans.get("configurations") != plans["configurations"]
        or not checkpoint.get("network_weights")
    ):
        raise ValueError("checkpoint 内部的训练数据、计划、fold 或标签与登记协议不符")


def _predictor(release, folder, files, device):
    import torch
    from nnunetv2.inference.predict_from_raw_data import nnUNetPredictor

    # As in nnU-Net's native loader, a .pth release is an operator-trusted
    # artifact. All three file hashes are bound to the separately pinned manifest.
    checkpoint = torch.load(files[0], map_location="cpu", weights_only=False)
    check_checkpoint_metadata(checkpoint, release, _object(files[1]), _object(files[2]))
    del checkpoint
    predictor = nnUNetPredictor(
        tile_step_size=0.5,
        use_gaussian=True,
        use_mirroring=False,
        device=device,
        perform_everything_on_device=False,
        allow_tqdm=False,
    )
    predictor.initialize_from_trained_model_folder(
        str(folder), use_folds=(release["fold"],), checkpoint_name="checkpoint_final.pth"
    )
    # The upstream initializer defers parameter loading until prediction.
    predictor.network.load_state_dict(predictor.list_of_parameters[0], strict=True)
    return predictor


@lru_cache(maxsize=4)
def _probe(python, timestamp, manifest_pin, checkpoint_sha):
    try:
        result = subprocess.run(
            [str(python), __file__, "--inspect"],
            capture_output=True,
            timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return "OASIS nnU-Net v2 运行环境无法启动或模型试载超时"
    if result.returncode:
        lines = result.stderr.decode("utf-8", errors="replace").splitlines()
        return "OASIS nnU-Net v2 环境或 checkpoint 试载失败：" + (
            lines[-1][-160:] if lines else "模型不兼容"
        )
    return None


def availability(shape, affine):
    try:
        release, _, files, _ = read_release()
        python = Path(os.environ.get(RUNTIME_ENV, ""))
        if not python.is_file():
            return "尚未配置 " + RUNTIME_ENV
        grid = np.asarray(affine)
        if len(shape) != 3 or min(shape) <= 0 or grid.shape != (4, 4) or not np.isfinite(grid).all():
            return "OASIS MRI 原图网格无效"
        axes = grid[:3, :3]
        lengths = np.linalg.norm(axes, axis=0)
        if not lengths.all() or not np.allclose(
            (axes / lengths).T @ (axes / lengths), np.eye(3), atol=1e-4
        ):
            return "nnU-Net SimpleITK 输入要求正交的空间方向"
        return _probe(python, python.stat().st_mtime_ns, os.environ[PIN_ENV], _sha(files[0]))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        return str(exc)


def remap(predicted, native_ids):
    if (
        predicted.dtype.kind not in "ui"
        or np.any(predicted < 0)
        or np.any(predicted >= len(native_ids))
    ):
        raise ValueError("模型输出了未登记的训练标签")
    return np.asarray(native_ids, np.uint8)[predicted]


def run_worker(expected_folder, work, predict_file):
    import torch
    from importlib.metadata import version

    release, folder, files, mapping = read_release()
    if folder.resolve() != expected_folder.resolve():
        raise ValueError("运行中的 OASIS 模型目录已变更")
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    predictor = _predictor(release, folder, files, device)
    transform = predict_file(predictor, work / "target.nii", work / "result")
    cfg = predictor.configuration_manager
    return {
        "framework": "nnunetv2 " + version("nnunetv2"),
        "device": str(device),
        "folds": [release["fold"]],
        "trainer": predictor.trainer_name,
        "configuration": "3d_fullres",
        "tta": False,
        "patch_size": cfg.patch_size,
        "network_spacing_mm": cfg.spacing,
        **transform,
        "network_axis_order": "reader zyx then plans.transpose_forward",
        "transpose_forward": predictor.plans_manager.transpose_forward,
        "fusion": "Gaussian sliding windows, step_size=0.5",
        "inverse_mapping": "nnU-Net probability resampling, inverse crop/orientation, verified native label map",
        "model_source": release["model_source"],
        "mapping_source": release["mapping_source"],
        "training_dataset": release["training_dataset"],
        "native_by_network": list(mapping),
        "manifest_sha256": os.environ[PIN_ENV],
        "label_schema_id": "oasis_local_v1",
    }


if __name__ == "__main__" and sys.argv[1:] == ["--inspect"]:
    import torch

    config, root, paths, _ = read_release()
    _predictor(config, root, paths, torch.device("cpu"))
