"""Read-only scoring of a single editable class against its paired reference."""
import base64
import hashlib
import json
from functools import lru_cache

import nibabel as nib
import numpy as np

from . import bi_jros, services as svc
from .imaging import MaskFormatError, decode_mask, extract_slice
from .scoring import counts, overlap_metrics
from .store import load_case


@lru_cache(maxsize=2)
def _read_evaluation_reference(path, mtime_ns):
    # The timestamp keys the cache so replacing a reference takes effect immediately.
    source = nib.as_closest_canonical(nib.load(path))
    labels = np.asanyarray(source.dataobj)
    if labels.ndim != 3 or not np.isin(labels, bi_jros.LABELS).all():
        raise svc.ServiceError(422, "评分参考的标签编号与本地 OASIS 类别表不匹配。")
    return np.asarray(labels, dtype=np.uint8), source.affine


def _measure(mask, reference):
    overlap = counts(mask, reference)
    return {"dice": overlap_metrics(overlap)[0], "false_positive": overlap.fp,
            "false_negative": overlap.fn, "both_empty": overlap.pred == overlap.gt == 0}


@lru_cache(maxsize=4)
def _file_sha(path, mtime_ns):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _known_atlas(conn, settings, lv_id, lv):
    paired = settings.data_dir / "raw/oasis_local/paired"
    files = [paired / folder / "oasis_atlas.nii.gz" for folder in ("imagesTr", "labelsTr")]
    if not all(p.is_file() for p in files):
        return False
    row = conn.execute("SELECT metadata_json FROM model_volumes WHERE label_version_id=?",
                       (lv.get("parent_id") or lv_id,)).fetchone()
    meta = json.loads(row[0]) if row else {}
    return all(meta.get(key) == _file_sha(path, path.stat().st_mtime_ns)
               for key, path in zip(("reference_sha256","reference_labels_sha256"), files))


def score_preview(conn, settings, lv_id, index, body):
    lv = svc.get_label_version(conn, lv_id)
    dataset = conn.execute("SELECT dataset_id FROM cases WHERE case_id=?", (lv["case_id"],)).fetchone()
    eligible = dataset and dataset[0] == "oasis_local" and (lv["method"] == "bi_jros_seg_decoder_v1" or
               (lv["method"] == bi_jros.ATLAS_METHOD and _known_atlas(conn, settings, lv_id, lv)))
    if not eligible:
        return {"available": False, "reason": "此任务尚无已核对类别编号的目标参考标注。"}

    current = bi_jros.edit_slice(conn, lv_id, index)
    h, w = current["height"], current["width"]
    if body.label_value <= 0 or body.label_value not in current["label_values"] or (body.height, body.width) != (h, w):
        raise svc.ServiceError(422, "预览类别或尺寸与本片不一致。")
    if body.revision != current["revision"]:
        raise svc.ServiceError(409, "本片草稿已更新，请返回工作台重新打开后评分。")
    try:
        preview = decode_mask(body.mask, h, w).astype(bool)
    except MaskFormatError as exc:
        raise svc.ServiceError(422, str(exc)) from exc

    case = load_case(lv["case_id"])
    labels = case.label
    if labels is None:
        # Image-only demo deployments may keep paired Testseg in a scoring-only directory.
        path = settings.data_dir / "evaluation" / "oasis_local" / (case.case_id + ".nii.gz")
        if not path.is_file():
            return {"available": False, "reason": "当前病例没有配对的参考标注。"}
        labels, affine = _read_evaluation_reference(path, path.stat().st_mtime_ns)
        if labels.shape != case.image.shape or not np.allclose(affine, case.meta["canonical_affine"], rtol=0, atol=1e-4):
            raise svc.ServiceError(422, "评分参考与当前影像空间不一致。")

    reference = extract_slice(labels, lv["plane"], index) == body.label_value
    saved = np.frombuffer(base64.b64decode(current["labels"]), np.uint8).reshape(h, w)
    before = saved == body.label_value
    # Score the same protected pixels that the normal class-save operation would accept.
    preview &= (saved == 0) | before
    return {"available": True, "before": _measure(before, reference), "after": _measure(preview, reference)}
