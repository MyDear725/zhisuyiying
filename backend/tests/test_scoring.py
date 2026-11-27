import math

import numpy as np

from app.scoring import aggregate, build_feedback, error_map, score_slice


def _sq(h, w, r0, r1, c0, c1):
    m = np.zeros((h, w), np.uint8)
    m[r0:r1, c0:c1] = 1
    return m


def _all_finite(d):
    if isinstance(d, dict):
        return all(_all_finite(v) for v in d.values())
    if isinstance(d, list):
        return all(_all_finite(v) for v in d)
    if isinstance(d, float):
        return math.isfinite(d)
    return True


def test_identical_masks_full_score():
    gt = _sq(30, 40, 5, 20, 10, 30)
    s = score_slice(gt.copy(), gt, None, (1.0, 1.0))
    assert s["dice"] == 1.0 and s["iou"] == 1.0 and s["fp"] == 0 and s["fn"] == 0
    agg = aggregate([s], 1.0)
    assert agg["dice"] == 1.0 and agg["area_diff_mm2"] == 0.0


def test_disjoint_masks_zero_overlap():
    gt = _sq(30, 40, 0, 10, 0, 10)
    pred = _sq(30, 40, 20, 30, 30, 40)
    s = score_slice(pred, gt, None, (1.0, 1.0))
    assert s["dice"] == 0.0 and s["iou"] == 0.0 and s["tp"] == 0
    assert s["components"]["detached_fp_components"] == 1
    assert s["components"]["missed_gt_components"] == 1


def test_empty_rules_no_nan():
    z = np.zeros((10, 10), np.uint8)
    both = score_slice(z, z, None, (1.0, 1.0))
    assert both["dice"] == 1.0 and both["iou"] == 1.0  # 规则：双方都为空 = 一致
    gt = _sq(10, 10, 2, 5, 2, 5)
    pred_empty = score_slice(z, gt, None, (1.0, 1.0))
    assert pred_empty["dice"] == 0.0 and pred_empty["iou"] == 0.0
    gt_empty = score_slice(gt, z, None, (1.0, 1.0))
    assert gt_empty["dice"] == 0.0
    for per in ([both], [pred_empty], [gt_empty], [both, pred_empty]):
        for i, s in enumerate(per):
            s["slice_index"] = i
        agg = aggregate(per, 1.0)
        fb = build_feedback(agg, per, 1.5)
        assert _all_finite(agg) and _all_finite(per) and fb
    agg = aggregate([both], 1.0)
    assert agg["area_diff_pct"] is None and agg["missed_fraction"] == 0.0


def test_partial_overlap_and_physical_area():
    gt = _sq(20, 20, 0, 10, 0, 10)      # 100 px
    pred = _sq(20, 20, 0, 10, 0, 5)     # 50 px，全部在 gt 内
    s = score_slice(pred, gt, None, (0.5, 2.0))  # 每像素 1.0 mm²
    assert s["dice"] == round(2 * 50 / 150, 4)
    assert s["iou"] == 0.5
    s["slice_index"] = 0
    agg = aggregate([s], 0.5 * 2.0)
    assert agg["gt_area_mm2"] == 100.0 and agg["pred_area_mm2"] == 50.0 and agg["area_diff_pct"] == -50.0
    s2 = score_slice(pred, gt, None, (0.5, 0.5))  # 每像素 0.25 mm²
    assert s2["gt_area_mm2"] == 25.0
    fb = build_feedback(agg, [s], 1.5)
    assert any(f["rule"] == "R4" for f in fb)  # 漏画
    assert any(f["rule"] == "R3" and "偏小" in f["text"] for f in fb)


def test_error_map_classes_and_parts():
    gt = _sq(10, 10, 0, 4, 0, 4)
    pred = _sq(10, 10, 2, 6, 2, 6)
    em = error_map(pred, gt)
    assert (em == 1).sum() == 4 and (em == 2).sum() == 12 and (em == 3).sum() == 12
    parts = np.zeros((10, 10), np.uint8)
    parts[0:4, 0:2] = 1
    parts[0:4, 2:4] = 2
    s = score_slice(pred, gt, parts, (1.0, 1.0))
    assert s["parts"]["anterior"]["recall"] == 0.0 and s["parts"]["posterior"]["recall"] == 0.5


def test_boundary_classification():
    gt = _sq(30, 30, 10, 20, 10, 20)
    ring = _sq(30, 30, 9, 21, 9, 21)    # 外扩 1 像素
    s = score_slice(ring, gt, None, (1.0, 1.0), tol_px=1.5)
    assert s["boundary"]["fp_far"] == 0 and s["boundary"]["fp_near"] == s["fp"] > 0
