"""Optional local model boundary. No label/GT field crosses this boundary."""
import hashlib
import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path

import numpy as np

from .config import PROJECT_ROOT
from .imaging import encode_mask
from .services import ServiceError

_LOCK = threading.Lock()
_HASHES = {}


def paths():
    return [Path(os.environ.get(key, "__not_configured__")) for key in
            ("ZSYY_MODEL_PYTHON", "ZSYY_MEDSAM_SOURCE", "ZSYY_MEDSAM_CHECKPOINT")]


def status():
    python, source, checkpoint = paths()
    configured = python.is_file() and (source / "segment_anything").is_dir() and checkpoint.is_file()
    return {"id": "medsam", "name": "MedSAM 框选分割", "configured": configured,
            "note": "用户框选当前切片，真实模型生成轮廓；不是整例自动分割。" if configured else "尚未配置本地模型环境和权重"}


def predict(image, box):
    if not status()["configured"]:
        raise ServiceError(409, "MedSAM未配置，请在设置中查看接入说明")
    h, w = image.shape
    if len(box) != 4 or not all(np.isfinite(box)) or not (0 <= box[0] < box[2] <= w and 0 <= box[1] < box[3] <= h):
        raise ServiceError(422, "请在影像范围内框选一个有效区域")
    if not _LOCK.acquire(blocking=False):
        raise ServiceError(409, "模型正在处理另一张切片，请稍候")
    try:
        python, source, checkpoint = paths()
        with tempfile.TemporaryDirectory(prefix="zsyy-model-") as folder:
            inp, out = Path(folder) / "input.npz", Path(folder) / "mask.npy"
            np.savez_compressed(inp, image=np.asarray(image, np.float32), box=np.array(box))
            proc = subprocess.run([str(python), str(PROJECT_ROOT / "scripts" / "medsam_worker.py"),
                                   "--source", str(source), "--checkpoint", str(checkpoint), "--input", str(inp), "--output", str(out)],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if proc.returncode or not out.is_file():
                raise ServiceError(503, "MedSAM推理失败：" + proc.stderr[-500:])
            mask = np.load(out, allow_pickle=False)
            if mask.shape != (h, w) or not np.isin(mask, [0, 1]).all():
                raise ServiceError(503, "模型返回的轮廓格式不正确")
            metadata = json.loads(proc.stdout.strip().splitlines()[-1])
        key = (str(checkpoint), checkpoint.stat().st_mtime_ns)
        if key not in _HASHES:
            with checkpoint.open("rb") as f:
                _HASHES[key] = hashlib.file_digest(f, "sha256").hexdigest()
        return {"mask": encode_mask(mask), "height": h, "width": w, "method": "medsam_box_v1",
                "checkpoint_sha256": _HASHES[key], "box": box, **metadata}
    except subprocess.TimeoutExpired as exc:
        raise ServiceError(504, "模型处理超过3分钟，请缩小任务或检查GPU") from exc
    finally:
        _LOCK.release()
