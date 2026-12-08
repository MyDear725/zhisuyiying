"""Read-only reference access, deliberately separate from candidate generation."""

import numpy as np
import nibabel as nib
from .imaging import extract_slice
from .store import load_case


def score(settings, case, task, version, plane, index, value, masks, valid, digest):
    result = {"available": False, "mask_digest": digest}
    if not valid.any():
        return result | {"reason": "此处尚无已推理或已手绘的评价范围"}
    folder = settings.data_dir / "evaluation" / task["task_id"]
    channels = task.get("protocol") == "overlap"
    ref_path = (
        folder / case.case_id / f"{value}.nii.gz" if channels else folder / (case.case_id + ".nii.gz")
    )
    # A derived binary task may be evaluated against its parent's original multi-class GT.
    derived = task.get("derived_from", {}).get(str(value))
    use_parent = False
    if not ref_path.is_file() and derived and task.get("source_task_id"):
        parent_file = (
            settings.data_dir / "evaluation" / task["source_task_id"] / (case.case_id + ".nii.gz")
        )
        if parent_file.is_file():
            ref_path = parent_file
            use_parent = True
    if ref_path.is_file():
        try:
            ref = nib.as_closest_canonical(nib.load(ref_path))
            affine = ref.affine.copy()
            unit = ref.header.get_xyzt_units()[0]
            affine[:3, :] *= {"mm": 1.0, "unknown": 1.0, "meter": 1000.0, "micron": 0.001}[unit]
        except (OSError, ValueError, KeyError, nib.filebasedimages.ImageFileError):
            return result | {"reason": "无法读取评价参考的影像或空间单位"}
        if ref.shape != case.image.shape or not np.allclose(
            affine, case.meta["canonical_affine"], rtol=0, atol=1e-4
        ):
            return result | {"reason": "参考标签与影像几何不匹配"}
        try:
            labels = np.asanyarray(ref.dataobj)
        except (OSError, EOFError, ValueError):
            return result | {"reason": "评价参考文件不完整"}
        source = "独立评价目录配对标签"
    else:
        # Built-in paired datasets store reference labels beside the image.
        if task.get("require_task_reference"):
            return result | {"reason": "当前任务需要单独配对的评价标签"}
        if channels:
            return result | {"reason": "此重叠通道缺少独立二值参考标签"}
        labels = load_case(case.case_id).label
        if labels is None or labels.shape != case.image.shape:
            return result | {"reason": "当前病例没有配对的评价参考标签"}
        source = "本机数据集配对标签"
    ref_slice = extract_slice(labels, plane, index)
    if channels:
        if not np.isin(ref_slice, [0, 1]).all():
            return result | {"reason": "重叠类别的参考通道必须为二值"}
        reference = ref_slice.astype(bool)
    elif derived and (
        use_parent or (not ref_path.is_file() and case.meta.get("dataset_id") == task["source_task_id"])
    ):
        reference = np.isin(ref_slice, derived)
    else:
        known = {int(k) for k in task["labels"]} | {0}
        if not np.isin(ref_slice, list(known)).all():
            return result | {"reason": "参考标签与当前任务的类别编号不一致"}
        reference = ref_slice == value
    target = reference & valid
    values = []
    for m in masks:
        m = m & valid
        tp = int((m & target).sum())
        fp = int((m & ~target).sum())
        fn = int((~m & target).sum())
        n = 2 * tp + fp + fn
        values.append({"dice": 2 * tp / n if n else None, "fp": fp, "fn": fn, "both_empty": n == 0})
    initial, before, after = values
    return {
        "available": True,
        "before": before["dice"],
        "after": after["dice"],
        "delta": after["dice"] - before["dice"]
        if before["dice"] is not None and after["dice"] is not None
        else None,
        "cumulative_before": initial["dice"],
        "counts": {"before": before, "after": after, "initial": initial},
        "mask_digest": digest,
        "evaluated_pixels": int(valid.sum()),
        "source": source,
    }
