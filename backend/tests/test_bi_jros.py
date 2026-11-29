import gzip
import io
import json
import zipfile

import nibabel as nib
import numpy as np
import pytest

from conftest import TEACHER, requires_data


@requires_data
def test_raw_prediction_isolated_from_gt_and_human_edits(client, monkeypatch):
    from app import bi_jros
    from app.store import load_case
    items = client.get("/api/admin/assistant/cases", headers=TEACHER).json()
    item = next((x for x in items if x["dataset_id"] == "oasis_local"), None)
    if not item:
        pytest.skip("OASIS not installed")
    case = load_case(item["id"])
    original = np.zeros(case.image.shape, np.uint8)
    original[30:60, 80:110, 40:80] = 11
    def predict(image):
        assert image is case.image
        return original.copy(), {"checkpoint_sha256": "test", "method": "bi_jros_seg_decoder_v1"}
    monkeypatch.setattr(bi_jros, "predict", predict)
    monkeypatch.setattr(bi_jros, "status", lambda: {"configured": True})
    class ForbiddenGT:
        def __getitem__(self, key):
            raise AssertionError("Inference read target GT")
        def __array__(self, *a, **kw):
            raise AssertionError("Inference read target GT")
    body = {"case_id": item["id"], "engine": "bi_jros", "request_id": "bijros-integration-test"}
    with monkeypatch.context() as ctx:
        ctx.setattr(case, "label", ForbiddenGT())
        response = client.post("/api/admin/assistant/start", json=body, headers=TEACHER)
    assert response.status_code == 200, response.text
    run = response.json()
    assert run["status"] == "awaiting_review"
    assert client.post("/api/admin/assistant/start", json=body, headers=TEACHER).json()["id"] == run["id"]
    lv = run["label_version_id"]
    si = 96
    raw = client.get(f"/api/admin/labels/{lv}/bi-jros/slices/{si}", headers=TEACHER).json()
    assert client.get(f"/api/admin/labels/{lv}/bi-jros/slices/9999", headers=TEACHER).status_code == 422
    assert client.get(f"/api/admin/labels/{lv}/bi-jros/evaluation").status_code == 403
    before = client.get(f"/api/admin/labels/{lv}/bi-jros/evaluation", headers=TEACHER).json()
    from app.imaging import encode_mask
    cleared = np.zeros((raw["height"], raw["width"]), np.uint8)
    assert client.put(f"/api/admin/labels/{lv}/slices/{si}", headers=TEACHER, json={"height":raw["height"],"width":raw["width"],"mask":encode_mask(cleared)}).status_code == 200
    assert client.get(f"/api/admin/labels/{lv}/bi-jros/slices/{si}", headers=TEACHER).json()["labels"] == raw["labels"]
    assert client.get(f"/api/admin/labels/{lv}/bi-jros/evaluation", headers=TEACHER).json() == before
    approved = client.post(f"/api/admin/labels/{lv}/approve", headers=TEACHER, json={}).json()["id"]
    download = client.get(f"/api/admin/labels/{approved}/export", headers=TEACHER)
    assert download.status_code == 200, download.text
    with zipfile.ZipFile(io.BytesIO(download.content)) as z:
        manifest = json.loads(z.read("manifest.json"))
        raw_nii = nib.Nifti1Image.from_bytes(gzip.decompress(z.read(manifest["raw_model_output"]["file"])))
        np.testing.assert_array_equal(np.asarray(raw_nii.dataobj), original)
        assert manifest["raw_model_output"]["immutable"] is True
        assert manifest["label"]["parent_id"] == lv


@requires_data
def test_unavailable_or_failed_bijros_does_not_fallback(client, monkeypatch):
    from app import bi_jros
    items = client.get("/api/admin/assistant/cases", headers=TEACHER).json()
    item = next((x for x in items if x["dataset_id"] == "oasis_local"), None)
    if not item:
        pytest.skip("OASIS not installed")
    body = {"case_id": item["id"], "engine": "bi_jros", "request_id": "bijros-failure-test"}
    monkeypatch.setattr(bi_jros, "status", lambda: {"configured": False})
    assert client.post("/api/admin/assistant/start", json=body, headers=TEACHER).status_code == 409
    monkeypatch.setattr(bi_jros, "status", lambda: {"configured": True})
    def fail(*a):
        raise RuntimeError("invalid checkpoint")
    monkeypatch.setattr(bi_jros, "predict", fail)
    assert client.post("/api/admin/assistant/start", json=body, headers=TEACHER).status_code == 503
    run = client.get("/api/admin/workflow/runs", headers=TEACHER).json()[0]
    assert run["status"] == "failed" and run["label_version_id"] is None
