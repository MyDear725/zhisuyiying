"""Direct inference with the frozen segmentation branch of the local BRBS study."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path
from time import perf_counter

import numpy as np
from scipy.ndimage import zoom

METHOD = "brbs_direct"
SOURCE = "https://github.com/YutingHe-list/BRBS"
LABELS = (0, 1, 11, 22, 33, 44, 46, 47, 48, 49, 50, 51, 52, 55)
NETWORK_SHAPE = (128, 128, 128)
GRIDS = {(160, 192, 224): (1.0, 1.0, 1.0), NETWORK_SHAPE: (1.25, 1.5, 1.75)}
WEIGHT_SHA256 = "2fbd0b3e761dcdf0b73e44e2d03376b367d6b941d061369bba92eb95fd90f3ea"
WEIGHT_SIZE = 23_566_526
SOURCE_HASHES = {
    "models/UNet.py": "994e6b25d2f64aa3cbce9259f35cfb687ee5d7d139eaa25b4031868c9945ae53",
    "utils/STN.py": "7d1c867d0882f760a907d10e90654a2fd7c46d80e6a3bd3f3e2d547d287d7218",
}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def paths():
    python = os.environ.get("ZSYY_BRBS_PYTHON") or os.environ.get("ZSYY_MODEL_PYTHON") or sys.executable
    return (Path(python), Path(os.environ.get("ZSYY_BRBS_SOURCE", "")),
            Path(os.environ.get("ZSYY_BRBS_CHECKPOINT", "")))


@lru_cache(maxsize=16)
def _digest(path, size, mtime):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def digest(path):
    stat = path.stat()
    return _digest(path, stat.st_size, stat.st_mtime_ns)


def verified_assets(source, weight):
    for name, expected in SOURCE_HASHES.items():
        path = source / name
        if not path.is_file():
            return "尚未配置 BRBS 源码 ZSYY_BRBS_SOURCE（models/UNet.py、utils/STN.py）"
        if digest(path) != expected:
            return "BRBS 源码 SHA-256 不匹配：" + name
    if not weight.is_file():
        return "尚未配置 BRBS 分割权重 ZSYY_BRBS_CHECKPOINT"
    if weight.stat().st_size != WEIGHT_SIZE:
        return "BRBS 分割权重长度不匹配，原实验 Seger 权重为 23,566,526 字节"
    if digest(weight) != WEIGHT_SHA256:
        return "BRBS 权重 SHA-256 与已核验的 ABIDE atlas → OASIS Seger 权重不匹配"
    return None


def _worker_error(proc):
    lines = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
    return lines[-1][-300:] if lines else str(proc.returncode)


@lru_cache(maxsize=4)
def _runtime(executable, mtime, source, weight, checkpoint_digest):
    try:
        result = subprocess.run(
            [str(executable), __file__, "probe", str(source), str(weight)],
            capture_output=True, timeout=45, creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "BRBS Python 无法启动或验证超时"
    if result.returncode:
        return "BRBS 运行环境或权重加载失败：" + _worker_error(result)
    return None


def availability(shape, affine):
    spacing = GRIDS.get(tuple(shape))
    grid = np.asarray(affine)
    if (spacing is None or grid.shape != (4, 4) or not np.isfinite(grid).all()
            or not np.allclose(grid[:3, :3], np.diag(spacing), atol=1e-3, rtol=0)):
        return "仅支持已核验 OASIS RAS 网格 160×192×224（1 mm）或原实验 128³（1.25×1.5×1.75 mm）"
    executable, source, weight = paths()
    problem = verified_assets(source, weight)
    if problem:
        return problem
    if not executable.is_file():
        return "尚未配置 BRBS Python（ZSYY_BRBS_PYTHON 或 ZSYY_MODEL_PYTHON）"
    return _runtime(executable.resolve(), executable.stat().st_mtime_ns, source.resolve(),
                    weight.resolve(), digest(weight))


def prepare_image(image):
    array = np.asarray(image, dtype=np.float32)
    if array.shape not in GRIDS or not np.isfinite(array).all():
        raise ValueError("BRBS 输入网格或影像强度无效")
    if array.shape != NETWORK_SHAPE:
        array = zoom(array, np.asarray(NETWORK_SHAPE) / array.shape, order=1, mode="nearest", prefilter=False)
    low, high = array.min(), array.max()
    if high <= low:
        raise ValueError("BRBS 无法归一化常量强度影像")
    return np.ascontiguousarray((array - low) / (high - low))


def native_labels(indices, shape):
    if (indices.shape != NETWORK_SHAPE or indices.dtype.kind not in "ui"
            or indices.min() < 0 or indices.max() >= len(LABELS)):
        raise ValueError("BRBS 输出类别或网格无效")
    labels = np.asarray(LABELS, dtype=np.uint8)[indices]
    if tuple(shape) != NETWORK_SHAPE:
        labels = zoom(labels, np.asarray(shape) / labels.shape, order=0, mode="nearest", prefilter=False)
    return labels


def load_network(source, weight):
    import torch

    problem = verified_assets(source, weight)
    if problem:
        raise ValueError(problem)
    sys.path.insert(0, str(source))
    from models.UNet import UNet_seg

    network = UNet_seg(n_channels=1, n_classes=len(LABELS))
    state = torch.load(weight, map_location="cpu", weights_only=True)
    network.load_state_dict(state, strict=True)
    return network.eval()


def run_worker(source, weight, folder):
    import torch

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    network = load_network(source, weight).to(device)
    image = np.load(folder / "image.npy", allow_pickle=False)
    cube = prepare_image(image)
    with torch.inference_mode():
        logits = network(torch.from_numpy(cube)[None, None].to(device))
        if not torch.isfinite(logits).all():
            raise ValueError("BRBS 输出含非有限值")
        indices = logits.argmax(dim=1)[0].cpu().numpy().astype(np.uint8)
    np.save(folder / "labels.npy", native_labels(indices, image.shape), allow_pickle=False)
    meta = {
        "method_id": METHOD, "framework": "PyTorch " + str(torch.__version__), "family": "few_shot",
        "device": str(device), "precision": "float32", "branch": "UNet_seg(target_image).argmax(1)",
        "architecture_source": SOURCE, "weight_origin": "本地复现实验 brbs_atlas_abide_seed42_corrected_20260820",
        "training_atlas": "ABIDE", "original_testset": "oasis_test", "target_dataset": "OASIS",
        "atlas_used_at_inference": False, "reference_label_used_at_inference": False,
        "checkpoint_sha256": digest(weight), "checkpoint_seed": 42, "checkpoint_epoch": 200,
        "source_sha256": SOURCE_HASHES, "network_shape": list(NETWORK_SHAPE), "network_axis_order": "RAS xyz",
        "native_shape": list(image.shape), "crop_bbox": None, "padding_before": [0, 0, 0],
        "padding_after": [0, 0, 0], "normalization": "per-case min/max after linear full-field resize",
        "input_interpolation": "linear", "inverse_mapping": "nearest-neighbor indices to native OASIS labels",
        "network_output_index_sha256": hashlib.sha256(indices.tobytes()).hexdigest(),
        "label_values": list(LABELS), "registration_used": False, "training_used": False,
    }
    (folder / "receipt.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def predict(case):
    from ..model_runtime import _LOCK
    from ..services import ServiceError

    problem = availability(case.image.shape, case.meta["canonical_affine"])
    if problem:
        raise ServiceError(409, problem)
    if np.min(case.image) == np.max(case.image):
        raise ServiceError(422, "BRBS 无法归一化常量强度影像")
    executable, source, weight = paths()
    if not _LOCK.acquire(blocking=False):
        raise ServiceError(409, "模型正在处理另一项任务")
    try:
        with tempfile.TemporaryDirectory(prefix="zsy-brbs-") as name:
            work = Path(name)
            np.save(work / "image.npy", case.image, allow_pickle=False)
            start = perf_counter()
            try:
                proc = subprocess.run(
                    [str(executable), __file__, "predict", str(source.resolve()), str(weight.resolve()), name],
                    capture_output=True, timeout=300, creationflags=NO_WINDOW,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ServiceError(503, "BRBS 推理运行失败或超时") from exc
            if proc.returncode:
                raise ServiceError(503, "BRBS 推理失败：" + _worker_error(proc))
            volume = np.load(work / "labels.npy", allow_pickle=False)
            if volume.shape != case.image.shape or not np.isin(volume, LABELS).all():
                raise ServiceError(503, "BRBS 输出空间或标签不匹配")
            meta = json.loads((work / "receipt.json").read_text(encoding="utf-8"))
            meta["worker_seconds"] = perf_counter() - start
            return volume, meta
    finally:
        _LOCK.release()


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    if command == "probe":
        load_network(*(Path(arg) for arg in args))
    elif command == "predict":
        run_worker(*(Path(arg) for arg in args))
    else:
        raise SystemExit("expected probe or predict")
