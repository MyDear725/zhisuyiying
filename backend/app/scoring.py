"""分割一致性评分与基于规则的中文反馈。

空掩膜规则（保证不会出现 NaN）：
  * 标准与作答都为空 -> Dice = IoU = 1.0（"一致为空"）
  * 仅一方为空       -> Dice = IoU = 0.0
多切片题目的总分采用"微平均"：先累加所有目标切片的 TP/FP/FN 再计算。

反馈只描述可以从掩膜直接验证的几何事实（覆盖、漏画、多画、边界距离、
连通区域、前/后部覆盖率），不做病理或诊断判断。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import ndimage

METRIC_NOTE = (
    "Dice 与 IoU 反映学生轮廓与数据集标准轮廓的重叠一致性（0~1，越大越一致），"
    "只衡量勾画一致性，不能代表全部医学学习能力，也不是临床诊断能力评价。"
)


@dataclass
class Counts:
    tp: int
    fp: int
    fn: int

    @property
    def pred(self) -> int:
        return self.tp + self.fp

    @property
    def gt(self) -> int:
        return self.tp + self.fn


def overlap_metrics(c: Counts) -> tuple[float, float]:
    denom_d = 2 * c.tp + c.fp + c.fn
    denom_i = c.tp + c.fp + c.fn
    if denom_d == 0:  # 双方都为空
        return 1.0, 1.0
    return 2 * c.tp / denom_d, c.tp / denom_i


def counts(pred: np.ndarray, gt: np.ndarray) -> Counts:
    if pred.shape != gt.shape:
        raise ValueError(f"掩膜尺寸不一致：作答 {pred.shape} vs 标准 {gt.shape}")
    p = pred.astype(bool)
    g = gt.astype(bool)
    return Counts(tp=int(np.sum(p & g)), fp=int(np.sum(p & ~g)), fn=int(np.sum(~p & g)))


def error_map(pred: np.ndarray, gt: np.ndarray) -> np.ndarray:
    """0 = 背景一致, 1 = 正确覆盖 (TP), 2 = 漏画 (FN), 3 = 多画 (FP)。"""
    p = pred.astype(bool)
    g = gt.astype(bool)
    out = np.zeros(p.shape, dtype=np.uint8)
    out[p & g] = 1
    out[~p & g] = 2
    out[p & ~g] = 3
    return out


def _boundary_split(pred: np.ndarray, gt: np.ndarray, tol_px: float) -> dict:
    """统计 FP/FN 像素中距离标准边界 <= tol_px 的比例。"""
    p = pred.astype(bool)
    g = gt.astype(bool)
    fp = p & ~g
    fn = ~p & g
    res = {"fp_near": 0, "fp_far": 0, "fn_near": 0, "fn_far": 0}
    if g.any():
        dist_outside = ndimage.distance_transform_edt(~g)  # 背景像素到最近前景的距离
        dist_inside = ndimage.distance_transform_edt(g)    # 前景像素到最近背景的距离
        res["fp_near"] = int(np.sum(fp & (dist_outside <= tol_px)))
        res["fp_far"] = int(np.sum(fp & (dist_outside > tol_px)))
        res["fn_near"] = int(np.sum(fn & (dist_inside <= tol_px)))
        res["fn_far"] = int(np.sum(fn & (dist_inside > tol_px)))
    else:
        res["fp_far"] = int(fp.sum())
    return res


def _components(pred: np.ndarray, gt: np.ndarray) -> dict:
    p = pred.astype(bool)
    g = gt.astype(bool)
    lab_p, n_p = ndimage.label(p)
    lab_g, n_g = ndimage.label(g)
    detached_fp = 0
    for i in range(1, n_p + 1):
        if not np.any(g[lab_p == i]):
            detached_fp += 1
    missed_gt = 0
    for i in range(1, n_g + 1):
        if not np.any(p[lab_g == i]):
            missed_gt += 1
    return {"pred_components": int(n_p), "gt_components": int(n_g),
            "detached_fp_components": detached_fp, "missed_gt_components": missed_gt}


def score_slice(pred: np.ndarray, gt: np.ndarray, gt_parts: np.ndarray | None,
                spacing2d: tuple[float, float], tol_px: float = 1.5) -> dict:
    c = counts(pred, gt)
    dice, iou = overlap_metrics(c)
    px_area = spacing2d[0] * spacing2d[1]
    out = {
        "tp": c.tp, "fp": c.fp, "fn": c.fn,
        "dice": round(dice, 4), "iou": round(iou, 4),
        "pred_area_px": c.pred, "gt_area_px": c.gt,
        "pred_area_mm2": round(c.pred * px_area, 2), "gt_area_mm2": round(c.gt * px_area, 2),
        "pixel_area_mm2": px_area,
        "boundary": _boundary_split(pred, gt, tol_px),
        "components": _components(pred, gt),
    }
    if gt_parts is not None:
        p = pred.astype(bool)
        parts = {}
        for lab, key in ((1, "anterior"), (2, "posterior")):
            region = gt_parts == lab
            n = int(region.sum())
            parts[key] = {"gt_px": n, "covered_px": int(np.sum(region & p)),
                          "recall": (round(float(np.sum(region & p)) / n, 4) if n else None)}
        out["parts"] = parts
    return out


def aggregate(per_slice: list[dict], px_area: float) -> dict:
    c = Counts(tp=sum(s["tp"] for s in per_slice), fp=sum(s["fp"] for s in per_slice),
               fn=sum(s["fn"] for s in per_slice))
    dice, iou = overlap_metrics(c)
    pred_mm2 = c.pred * px_area
    gt_mm2 = c.gt * px_area
    diff = pred_mm2 - gt_mm2
    return {
        "dice": round(dice, 4), "iou": round(iou, 4),
        "tp": c.tp, "fp": c.fp, "fn": c.fn,
        "pred_area_mm2": round(pred_mm2, 2), "gt_area_mm2": round(gt_mm2, 2),
        "area_diff_mm2": round(diff, 2),
        "area_diff_pct": (round(100.0 * diff / gt_mm2, 1) if gt_mm2 > 0 else None),
        "missed_fraction": (round(c.fn / c.gt, 4) if c.gt else 0.0),
        "extra_fraction": (round(c.fp / c.pred, 4) if c.pred else 0.0),
        "area_unit": "mm²",
        "pixel_area_mm2": px_area,
    }


def _pct(x: float) -> str:
    return f"{100 * x:.0f}%"


def build_feedback(summary: dict, per_slice: list[dict], tol_mm: float, parts_names: dict | None = None) -> list[dict]:
    """生成可验证的规则反馈。每条包含 level(good/info/warn) 与 rule 编号，便于追溯。"""
    fb: list[dict] = []
    d = summary["dice"]
    if d >= 0.85:
        fb.append({"rule": "R1", "level": "good", "text": f"总体 Dice = {d:.2f}，与标准轮廓高度一致。"})
    elif d >= 0.7:
        fb.append({"rule": "R1", "level": "info", "text": f"总体 Dice = {d:.2f}，大体一致，边界仍有改进空间。"})
    else:
        fb.append({"rule": "R1", "level": "warn", "text": f"总体 Dice = {d:.2f}，与标准轮廓差异较大，建议对照叠加图复习。"})

    empty = [s["slice_index"] for s in per_slice if s["pred_area_px"] == 0 and s["gt_area_px"] > 0]
    if empty:
        fb.append({"rule": "R2", "level": "warn",
                   "text": f"切片 {', '.join(map(str, empty))} 未勾画任何区域（按规则计为 0 分）。"})

    if summary["gt_area_mm2"] > 0:
        ratio = summary["pred_area_mm2"] / summary["gt_area_mm2"]
        if ratio < 0.8:
            fb.append({"rule": "R3", "level": "warn",
                       "text": f"勾画总面积为标准面积的 {_pct(ratio)}，整体偏小。"})
        elif ratio > 1.25:
            fb.append({"rule": "R3", "level": "warn",
                       "text": f"勾画总面积为标准面积的 {_pct(ratio)}，整体偏大。"})

    fn = summary["fn"]
    fp = summary["fp"]
    fn_near = sum(s["boundary"]["fn_near"] for s in per_slice)
    fp_near = sum(s["boundary"]["fp_near"] for s in per_slice)
    if summary["missed_fraction"] >= 0.15:
        where = ("主要位于标准边界附近（贴边未画满）" if fn and fn_near / fn >= 0.6
                 else "包含距离边界较远的内部区域")
        fb.append({"rule": "R4", "level": "warn",
                   "text": f"存在漏画区域：约 {_pct(summary['missed_fraction'])} 的标准区域未被覆盖，{where}。"})
    if summary["extra_fraction"] >= 0.15:
        where = (f"多画区域集中于标准边界外 {tol_mm:g} mm 以内" if fp and fp_near / fp >= 0.6
                 else f"有较多多画区域距离标准边界超过 {tol_mm:g} mm")
        fb.append({"rule": "R5", "level": "warn",
                   "text": f"存在多画区域：约 {_pct(summary['extra_fraction'])} 的勾画像素在标准区域之外，{where}。"})

    detached = sum(s["components"]["detached_fp_components"] for s in per_slice)
    missed_cc = sum(s["components"]["missed_gt_components"] for s in per_slice)
    if detached:
        fb.append({"rule": "R6", "level": "warn",
                   "text": f"有 {detached} 处勾画区域与标准区域完全不相连，请确认是否画到了其他结构上。"})
    if missed_cc:
        fb.append({"rule": "R7", "level": "warn",
                   "text": f"有 {missed_cc} 个标准连通区域完全没有被勾画到。"})

    # 前/后部覆盖率（来自数据集原始标签 1/2）
    tot = {"anterior": [0, 0], "posterior": [0, 0]}
    for s in per_slice:
        for k in tot:
            part = s.get("parts", {}).get(k)
            if part:
                tot[k][0] += part["covered_px"]
                tot[k][1] += part["gt_px"]
    rec = {k: (v[0] / v[1] if v[1] else None) for k, v in tot.items()}
    if rec["anterior"] is not None and rec["posterior"] is not None:
        if abs(rec["anterior"] - rec["posterior"]) >= 0.2:
            pn = parts_names or {"1": "前部", "2": "后部", "structure": "海马"}
            weaker = pn["1"] if rec["anterior"] < rec["posterior"] else pn["2"]
            fb.append({"rule": "R8", "level": "info",
                       "text": f"按数据集原始标签统计：{pn.get('structure', '')}{pn['1']}覆盖率 {_pct(rec['anterior'])}，"
                               f"{pn['2']}覆盖率 {_pct(rec['posterior'])}，{weaker}漏画相对更多。"})
    if len(fb) == 1 and d >= 0.85:
        fb.append({"rule": "R9", "level": "good", "text": "未发现明显的漏画或多画模式。"})
    return fb
