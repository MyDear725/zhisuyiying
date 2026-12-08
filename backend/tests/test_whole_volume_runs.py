import io

import nibabel as nib
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import method_registry
from app.config import get_settings
from app.main import create_app
from app.imaging_routes import validate_whole_volume
from app.services import ServiceError
from app.segmentation_methods import lung_threshold


def test_whole_volume_api_rejects_roi_and_preserves_each_method(monkeypatch, tmp_path):
    monkeypatch.setenv("ZSYY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ZSYY_DB_PATH", str(tmp_path / "app.db"))
    api = TestClient(create_app(get_settings()), headers={"X-Demo-Role": "teacher"})
    root = "/api/admin"
    endpoint = root + "/segmentation/whole-volume-runs"
    shape = (14, 11, 8)
    task = "msd_task02_heart"
    nii = nib.Nifti1Image(np.ones(shape, np.float32), np.eye(4))
    uploaded = api.post(root + "/cases/import-target", data={"task_id": task},
                        files={"image": ("case.nii", io.BytesIO(nii.to_bytes()))}).json()
    body = dict(case_id=uploaded["case_id"], task_id=task, method_id="seeded_region_growing", request_id="a")
    monkeypatch.setattr(method_registry.pretrained, "availability", lambda *args: None)
    assert api.post(endpoint, json=body).status_code == 422
    body.update(method_id="nnunet_v2_heart")
    assert api.post(endpoint, json=body | {"prompt": {"slice_index": 3}}).status_code == 422

    calls = []
    def predict(case, task_def, method):
        assert case.label is None
        calls.append(method)
        return np.ones(case.image.shape, np.uint8), {"test_double": True}
    monkeypatch.setattr(method_registry.pretrained, "predict", predict)
    api.post(endpoint, json=body).raise_for_status()
    first = api.post(endpoint, json=body).json()
    assert first["status"] == "succeeded" and first["coverage"]["scope"] == "volume"
    assert api.post(endpoint, json=body | {"method_id": "nnunet_v1_heart"}).status_code == 409
    other = body | {"method_id": "nnunet_v1_heart", "request_id": "b"}
    api.post(endpoint, json=other).raise_for_status()
    second = api.get(root + "/segmentation/runs/b").json()
    assert second["status"] == "succeeded"
    assert second["label_version_id"] != first["label_version_id"]
    assert calls == ["nnunet_v2_heart", "nnunet_v1_heart"]

    for reason, arr in [("尺寸", np.ones((14, 11, 1), np.uint8)), ("标签", np.full(shape, 2, np.uint8))]:
        monkeypatch.setattr(method_registry.pretrained, "predict", lambda *args: (arr, {}))
        rid = "bad-" + reason
        api.post(endpoint, json=body | {"request_id": rid}).raise_for_status()
        failed = api.get(root + "/segmentation/runs/" + rid).json()
        assert failed["status"] == "failed" and reason in failed["reason"]
        assert "label_version_id" not in failed


def test_traditional_lung_fields_exclude_external_air():
    from types import SimpleNamespace
    grid = np.indices((60, 60, 30))
    x, y, z = grid
    body = ((x - 30)/26)**2 + ((y - 30)/21)**2 < 1
    left = ((x-20)/7)**2 + ((y-30)/12)**2 + ((z-15)/11)**2 < 1
    right = ((x-40)/7)**2 + ((y-30)/12)**2 + ((z-15)/11)**2 < 1
    image = np.where(body, 40, -1000).astype(np.float32)
    image[left | right] = -800
    case = SimpleNamespace(image=image, meta={"spacing_mm":[2.0]*3,"intensity_min":-1000})
    result, receipt = lung_threshold.predict(case)
    assert result.shape == image.shape and result[20,30,15] and result[40,30,15]
    assert not result[~body].any() and np.count_nonzero(result[:,:,9]) and np.count_nonzero(result[:,:,19])
    assert receipt["foreground_voxels"] == int(result.sum())


def test_full_size_array_from_roi_is_not_a_whole_volume_run():
    shape = (9, 8, 6)
    result = {"volume": np.zeros(shape, np.uint8), "coverage": {"scope": "roi", "target_ids": [1]}}
    with pytest.raises(ServiceError, match="整卷"):
        validate_whole_volume(result, shape, [1])


def test_tumour_reference_is_never_scored_as_lung_fields(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app import imaging_evaluation
    monkeypatch.setattr(imaging_evaluation, "load_case", lambda *_: pytest.fail("unexpected tumour reference"))
    task = next(t for t in method_registry.tasks() if t["task_id"] == "thoracic_lungs_ct")
    result = imaging_evaluation.score(SimpleNamespace(data_dir=tmp_path), SimpleNamespace(case_id="lung_053"),
                                      task, {}, "axial", 0, 1, [], np.ones((3,5), bool), "test")
    assert not result["available"] and "单独" in result["reason"]
