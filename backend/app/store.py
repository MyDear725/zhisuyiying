"""派生数据（离线生成的规范化病例 .npz）的只读访问层，带内存缓存。"""
from __future__ import annotations

import json
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from .config import get_settings
from .imaging import extract_slice, in_plane_spacing, orientation_labels, slice_shape


@dataclass
class CaseVolume:
    case_id: str
    image: np.ndarray          # float32, RAS+ 规范化
    label: np.ndarray | None  # Uploaded targets have no reference segmentation.
    meta: dict

    @property
    def axcodes(self) -> tuple[str, str, str]:
        return tuple(self.meta["canonical_axcodes"])  # type: ignore[return-value]

    @property
    def zooms(self) -> tuple[float, float, float]:
        return tuple(self.meta["spacing_mm"])  # type: ignore[return-value]

    def image_slice(self, plane: str, index: int) -> np.ndarray:
        return extract_slice(self.image, plane, index)

    def label_slice(self, plane: str, index: int) -> np.ndarray:
        """原始多类别标签切片（0/1/2）。"""
        if self.label is None:
            raise ValueError("该影像未提供目标标签")
        return extract_slice(self.label, plane, index)

    def target_slice(self, plane: str, index: int, fg_labels: list[int]) -> np.ndarray:
        return np.isin(self.label_slice(plane, index), fg_labels).astype(np.uint8)

    def slice_hw(self, plane: str) -> tuple[int, int]:
        return slice_shape(self.image.shape, plane)

    def spacing2d(self, plane: str) -> tuple[float, float]:
        return in_plane_spacing(self.zooms, plane)

    def orientation(self, plane: str) -> dict:
        return orientation_labels(self.axcodes, plane)


def case_path(case_id: str, cases_dir: Path | None = None) -> Path:
    d = cases_dir or get_settings().cases_dir
    if not case_id.replace("_", "").isalnum():
        raise ValueError(f"非法病例编号：{case_id!r}")
    return d / f"{case_id}.npz"


# 按内存占用限制的 LRU 缓存：不同数据集的体数据大小差异很大（海马约 0.3 MB/例，心脏 MRI 约 60 MB/例），
# 只按条目数限制会在大体积数据集上占满内存。上限可用 ZSYY_CASE_CACHE_MB 调整（默认 1024）。
_CACHE: "OrderedDict[tuple[str, float], CaseVolume]" = OrderedDict()
_CACHE_BYTES = 0
_CACHE_LOCK = threading.Lock()


def _cache_limit() -> int:
    return int(os.environ.get("ZSYY_CASE_CACHE_MB", "1024")) * 1024 * 1024


def _load(path_str: str, mtime: float) -> CaseVolume:
    global _CACHE_BYTES
    key = (path_str, mtime)
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            return hit
    with np.load(path_str, allow_pickle=False) as z:
        image = z["image"].astype(np.float32)
        label = z["label"] if "label" in z else None
        meta = json.loads(str(z["meta"]))
    vol = CaseVolume(case_id=meta["case_id"], image=image, label=label, meta=meta)
    size = image.nbytes + (label.nbytes if label is not None else 0)
    with _CACHE_LOCK:
        if key not in _CACHE:
            _CACHE[key] = vol
            _CACHE_BYTES += size
            while _CACHE_BYTES > _cache_limit() and len(_CACHE) > 1:
                _, old = _CACHE.popitem(last=False)
                _CACHE_BYTES -= old.image.nbytes + (old.label.nbytes if old.label is not None else 0)
    return vol


_RESOLVED: dict[tuple[str, str], Path] = {}


def resolve_case_path(case_id: str, settings=None) -> Path:
    """病例编号全局唯一：先查默认数据集目录 data/derived/cases，再查 data/derived/<数据集>/cases。"""
    s = settings or get_settings()
    key = (str(s.data_dir), case_id)
    hit = _RESOLVED.get(key)
    if hit is not None and hit.is_file():
        return hit
    p = case_path(case_id, s.cases_dir)
    if not p.is_file():
        for d in sorted((s.data_dir / "derived").glob("*/cases")):
            q = d / p.name
            if q.is_file():
                p = q
                break
    if p.is_file():
        _RESOLVED[key] = p
    return p


def load_case(case_id: str) -> CaseVolume:
    p = resolve_case_path(case_id)
    if not p.is_file():
        raise FileNotFoundError(f"未找到病例派生数据：{p.name}，请先运行 scripts/init_data.py")
    return _load(str(p), p.stat().st_mtime)


@lru_cache(maxsize=2)
def _image_only(path, mtime):
    with np.load(path, allow_pickle=False) as archive:
        source = json.loads(str(archive["meta"]))
        geometry_keys = ("case_id","dataset_id","modality","plane","series","channels","shape","orig_shape",
                         "canonical_affine","orig_affine","canonical_axcodes","orig_axcodes","spacing_mm",
                         "canonical_to_native","native_to_canonical","p_low","p_high","sha256")
        meta = {key:source[key] for key in geometry_keys if key in source}
        image = np.asarray(archive["image"], dtype=np.float32)
    image.flags.writeable = False
    return CaseVolume(meta["case_id"], image, None, meta)


def load_image_case(case_id: str, cases_dir: Path | None = None, *, settings=None) -> CaseVolume:
    """Load only image and geometry members; labels stay outside inference and review."""
    path = case_path(case_id, cases_dir) if cases_dir is not None else resolve_case_path(case_id, settings)
    return _image_only(str(path), path.stat().st_mtime_ns)
