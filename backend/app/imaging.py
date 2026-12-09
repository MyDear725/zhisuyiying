"""影像方向、切面提取与掩膜编解码。

所有派生体数据均已通过 nibabel.as_closest_canonical 转换为 RAS+ 体素顺序
（仅做轴置换/翻转，不做插值重采样，因此标签取值保持不变）。

二维显示约定（行 = 屏幕从上到下，列 = 屏幕从左到右）：
  sagittal 矢状面：固定 x；屏幕上方 = S（上），左侧 = A（前）
  coronal  冠状面：固定 y；屏幕上方 = S，左侧 = R（患者右侧，放射学约定）
  axial    轴状面：固定 z；屏幕上方 = A，左侧 = R（放射学约定）

方位字母由规范化后影像仿射矩阵的 aff2axcodes 结果推导，而不是硬编码猜测。
"""
from __future__ import annotations

import base64
import zlib
from dataclasses import dataclass

import numpy as np

OPPOSITE = {"R": "L", "L": "R", "A": "P", "P": "A", "S": "I", "I": "S"}
LETTER_ZH = {"R": "右", "L": "左", "A": "前", "P": "后", "S": "上", "I": "下"}
PLANE_ZH = {"sagittal": "矢状面", "coronal": "冠状面", "axial": "轴状面"}


@dataclass(frozen=True)
class PlaneSpec:
    fixed_axis: int      # 被固定的体素轴
    row_axis: int        # 显示行对应的体素轴
    col_axis: int        # 显示列对应的体素轴
    row_flip: bool       # True: 行索引增加 = 体素索引减少（即正方向在屏幕上方）
    col_flip: bool       # True: 正方向在屏幕左侧


PLANES: dict[str, PlaneSpec] = {
    "sagittal": PlaneSpec(fixed_axis=0, row_axis=2, col_axis=1, row_flip=True, col_flip=True),
    "coronal": PlaneSpec(fixed_axis=1, row_axis=2, col_axis=0, row_flip=True, col_flip=True),
    "axial": PlaneSpec(fixed_axis=2, row_axis=1, col_axis=0, row_flip=True, col_flip=True),
}


def n_slices(shape: tuple[int, ...], plane: str) -> int:
    return int(shape[PLANES[plane].fixed_axis])


def extract_slice(vol: np.ndarray, plane: str, index: int) -> np.ndarray:
    """从 RAS+ 规范化体数据中取出按显示约定排列的二维切片（行, 列）。"""
    spec = PLANES[plane]
    if not 0 <= index < vol.shape[spec.fixed_axis]:
        raise IndexError(f"切片索引 {index} 超出范围 [0, {vol.shape[spec.fixed_axis] - 1}]")
    sl = np.take(vol, index, axis=spec.fixed_axis)
    # 剩余两轴保持原相对顺序
    remaining = [a for a in range(3) if a != spec.fixed_axis]
    order = [remaining.index(spec.row_axis), remaining.index(spec.col_axis)]
    sl = np.transpose(sl, order)
    if spec.row_flip:
        sl = sl[::-1, :]
    if spec.col_flip:
        sl = sl[:, ::-1]
    return np.ascontiguousarray(sl)


def insert_slice(vol: np.ndarray, plane: str, index: int, sl2d: np.ndarray) -> None:
    """extract_slice 的逆操作（就地写入）。"""
    spec = PLANES[plane]
    s = sl2d
    if spec.col_flip:
        s = s[:, ::-1]
    if spec.row_flip:
        s = s[::-1, :]
    remaining = [a for a in range(3) if a != spec.fixed_axis]
    order = [remaining.index(spec.row_axis), remaining.index(spec.col_axis)]
    inv = np.argsort(order)
    s = np.transpose(s, inv)
    idx = [slice(None)] * 3
    idx[spec.fixed_axis] = index
    vol[tuple(idx)] = s


def slice_shape(shape: tuple[int, ...], plane: str) -> tuple[int, int]:
    spec = PLANES[plane]
    return int(shape[spec.row_axis]), int(shape[spec.col_axis])


def in_plane_spacing(zooms: tuple[float, ...], plane: str) -> tuple[float, float]:
    """返回 (行方向间距, 列方向间距)，单位 mm。"""
    spec = PLANES[plane]
    return float(zooms[spec.row_axis]), float(zooms[spec.col_axis])


def orientation_labels(axcodes: tuple[str, str, str], plane: str) -> dict:
    """根据规范化影像的轴编码，计算屏幕四边的方位字母。"""
    spec = PLANES[plane]
    row_pos = axcodes[spec.row_axis]  # 体素索引增大的方向
    col_pos = axcodes[spec.col_axis]
    top = row_pos if spec.row_flip else OPPOSITE[row_pos]
    left = col_pos if spec.col_flip else OPPOSITE[col_pos]
    out = {"top": top, "bottom": OPPOSITE[top], "left": left, "right": OPPOSITE[left]}
    return {k: {"letter": v, "zh": LETTER_ZH[v]} for k, v in out.items()}


# ---------------------------------------------------------------- 掩膜编解码


class MaskFormatError(ValueError):
    pass


def encode_mask(mask: np.ndarray) -> str:
    """二值掩膜 -> base64（行优先 uint8，每像素 1 字节，值 0/1）。"""
    return base64.b64encode(np.ascontiguousarray(mask, dtype=np.uint8).tobytes()).decode("ascii")


def encode_labels(arr: np.ndarray) -> str:
    """多类别标签（0/1/2）-> base64，格式同 encode_mask。"""
    return base64.b64encode(np.ascontiguousarray(arr, dtype=np.uint8).tobytes()).decode("ascii")


def pack_label_layers(section: np.ndarray) -> dict[str, str]:
    """Exclusive labels as binary display layers. The keys retain their full integer IDs."""
    return {str(int(value)): encode_mask(np.packbits(section == value, bitorder="little"))
            for value in np.unique(section) if value > 0}


def decode_mask(b64: str, height: int, width: int) -> np.ndarray:
    """严格解码前端提交的掩膜，校验长度和取值。"""
    try:
        raw = base64.b64decode(b64, validate=True)
    except Exception as exc:  # binascii.Error
        raise MaskFormatError(f"掩膜不是合法的 base64 编码：{exc}") from exc
    expected = height * width
    if len(raw) != expected:
        raise MaskFormatError(
            f"掩膜长度为 {len(raw)} 字节，但切片尺寸 {height}×{width} 需要 {expected} 字节（每像素 1 字节）"
        )
    arr = np.frombuffer(raw, dtype=np.uint8).reshape(height, width)
    bad = np.setdiff1d(np.unique(arr), [0, 1])
    if bad.size:
        raise MaskFormatError(f"掩膜只允许取值 0 或 1，发现非法取值：{bad[:5].tolist()}")
    return arr.astype(np.uint8)


def pack_blob(mask: np.ndarray) -> bytes:
    return zlib.compress(np.ascontiguousarray(mask, dtype=np.uint8).tobytes(), 6)


def unpack_blob(blob: bytes, height: int, width: int) -> np.ndarray:
    return np.frombuffer(zlib.decompress(blob), dtype=np.uint8).reshape(height, width).copy()


def normalize_intensity(img2d: np.ndarray, p_low: float, p_high: float) -> np.ndarray:
    denom = max(p_high - p_low, 1e-6)
    return np.clip((img2d.astype(np.float32) - p_low) / denom, 0.0, 1.0)
