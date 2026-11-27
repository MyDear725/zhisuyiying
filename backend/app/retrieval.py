"""可解释、CPU 可运行的相似切片检索基线：归一化灰度 + HOG 特征，余弦相似度。

特征只由影像强度计算，不使用任何标签（包括查询切片的 GT）。
检索库只包含"学习参考库"分组的切片；查询时排除同一影像（病例）。
注意：数据集没有可靠的受试者映射，因此无法排除同一受试者的对侧海马等影像。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np
from skimage.feature import hog
from skimage.transform import resize

from .imaging import normalize_intensity

INDEX_FEATURES = "features.npy"
INDEX_ENTRIES = "entries.json"
INDEX_META = "meta.json"
TRANSFER_MASKS = "transfer_masks.npz"


def compute_feature(img2d: np.ndarray, p_low: float, p_high: float, cfg: dict) -> np.ndarray:
    h, w = cfg["resize_hw"]
    x = normalize_intensity(img2d, p_low, p_high)
    x = resize(x, (h, w), order=1, anti_aliasing=True, preserve_range=True).astype(np.float32)
    inten = x.ravel() - x.mean()
    n = np.linalg.norm(inten)
    inten = inten / n if n > 1e-8 else inten
    hg = hog(x, orientations=cfg["hog_orientations"], pixels_per_cell=tuple(cfg["hog_pixels_per_cell"]),
             cells_per_block=tuple(cfg["hog_cells_per_block"]), feature_vector=True).astype(np.float32)
    n = np.linalg.norm(hg)
    hg = hg / n if n > 1e-8 else hg
    feat = np.concatenate([np.sqrt(cfg["weight_intensity"]) * inten, np.sqrt(cfg["weight_hog"]) * hg])
    n = np.linalg.norm(feat)
    return (feat / n if n > 1e-8 else feat).astype(np.float32)


@dataclass
class RetrievalIndex:
    features: np.ndarray       # (N, D)，L2 归一化
    entries: list[dict]        # 每行对应的 {case_id, plane, slice_index, modality, target}
    meta: dict
    transfer: dict | None = None  # 仅用于"检索标签迁移"候选生成的参考掩膜（不参与检索计算）
    _filters: dict = field(default_factory=dict, repr=False)
    _case_arr: np.ndarray | None = field(default=None, repr=False)

    def _base_mask(self, plane: str, modality: str, target: str) -> np.ndarray:
        key = (plane, modality, target)
        if key not in self._filters:
            self._filters[key] = np.array([e["plane"] == plane and e["modality"] == modality and e["target"] == target
                                           for e in self.entries], dtype=bool)
        return self._filters[key]

    def search(self, query: np.ndarray, *, plane: str, modality: str, target: str,
               exclude_case_ids: set[str], k: int, one_per_case: bool = True) -> list[dict]:
        # 1) 元数据过滤 + 排除指定影像
        if self._case_arr is None:
            self._case_arr = np.array([e["case_id"] for e in self.entries])
        mask = self._base_mask(plane, modality, target)
        if exclude_case_ids:
            mask = mask & ~np.isin(self._case_arr, list(exclude_case_ids))
        if not mask.any():
            return []
        idx = np.nonzero(mask)[0]
        # 2) 余弦相似度（特征已 L2 归一化，点积即余弦）
        sims = (self.features @ query)[idx]
        order = np.argsort(-sims, kind="stable")
        out, seen = [], set()
        for o in order:
            row = int(idx[o])
            e = self.entries[row]
            if one_per_case and e["case_id"] in seen:
                continue
            seen.add(e["case_id"])
            out.append({**e, "row": row, "cosine": round(float(sims[o]), 4)})
            if len(out) >= k:
                break
        return out

    def transfer_mask(self, row: int) -> np.ndarray | None:
        if self.transfer is None:
            return None
        off, h, w = (int(v) for v in self.transfer["index"][row])
        return self.transfer["flat"][off:off + h * w].reshape(h, w)


def save_index(dir_: Path, features: np.ndarray, entries: list[dict], meta: dict,
               transfer_masks: list[np.ndarray] | None = None) -> None:
    dir_.mkdir(parents=True, exist_ok=True)
    if transfer_masks is not None:
        offs, flat, o = [], [], 0
        for m in transfer_masks:
            offs.append((o, m.shape[0], m.shape[1]))
            flat.append(m.astype(np.uint8).ravel())
            o += m.size
        np.savez_compressed(dir_ / TRANSFER_MASKS, flat=np.concatenate(flat), index=np.array(offs, dtype=np.int64))
    np.save(dir_ / INDEX_FEATURES, features.astype(np.float32))
    (dir_ / INDEX_ENTRIES).write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
    (dir_ / INDEX_META).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


@lru_cache(maxsize=8)  # 每个数据集一个索引
def _load(dir_str: str, mtime: float) -> RetrievalIndex:
    d = Path(dir_str)
    transfer = None
    if (d / TRANSFER_MASKS).is_file():
        with np.load(d / TRANSFER_MASKS) as z:
            transfer = {"flat": z["flat"], "index": z["index"]}
    return RetrievalIndex(
        features=np.load(d / INDEX_FEATURES),
        entries=json.loads((d / INDEX_ENTRIES).read_text(encoding="utf-8")),
        meta=json.loads((d / INDEX_META).read_text(encoding="utf-8")),
        transfer=transfer,
    )


def load_index(dir_: Path) -> RetrievalIndex:
    f = dir_ / INDEX_FEATURES
    if not f.is_file():
        raise FileNotFoundError("检索索引不存在，请运行 scripts/build_index.py 或 scripts/init_data.py")
    return _load(str(dir_), f.stat().st_mtime)
