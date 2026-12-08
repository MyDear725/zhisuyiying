import sqlite3
from types import SimpleNamespace

import nibabel as nib
import numpy as np
import pytest

from app import preview_dice, services
from app.imaging import encode_mask


def test_image_only_preview_requires_a_matching_reference(tmp_path, monkeypatch):
    case_id = "oasis_demo"
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE cases(case_id, dataset_id)")
    db.execute("INSERT INTO cases VALUES (?, 'oasis_local')", (case_id,))
    lv = {"case_id": case_id, "method": "bi_jros_seg_decoder_v1", "plane": "coronal"}
    monkeypatch.setattr(services, "get_label_version", lambda *args: lv)
    image = np.zeros((3, 2, 4), np.float32)
    case = SimpleNamespace(case_id=case_id, image=image, label=None, meta={"canonical_affine": np.eye(4)})
    monkeypatch.setattr(preview_dice, "load_case", lambda _: case)
    mask = encode_mask(np.zeros((4, 3), np.uint8))
    frame = dict(height=4, width=3, labels=mask, label_values=[0, 22], revision=0)
    monkeypatch.setattr(preview_dice.bi_jros, "edit_slice", lambda *args: frame)
    body = SimpleNamespace(height=4, width=3, revision=0, label_value=22, mask=mask)
    def score():
        return preview_dice.score_preview(db, SimpleNamespace(data_dir=tmp_path), 1, 0, body)

    assert not score()["available"]
    path = tmp_path / "evaluation" / "oasis_local" / (case_id + ".nii.gz")
    path.parent.mkdir(parents=True)
    nib.save(nib.Nifti1Image(np.zeros(image.shape, np.uint8), np.eye(4)), path)
    result = score()
    assert result["before"] == result["after"] == {"dice": 1, "both_empty": True, "false_positive": 0, "false_negative": 0}
    case.meta["canonical_affine"] = np.diag([2, 1, 1, 1])
    with pytest.raises(services.ServiceError, match="空间不一致"):
        score()
    lv["method"] = preview_dice.bi_jros.ATLAS_METHOD
    assert not score()["available"]
    db.close()
