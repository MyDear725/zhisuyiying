import io
import json
import zipfile

import numpy as np
import pytest

from conftest import TEACHER, requires_data


@requires_data
def test_guided_start_edit_export_and_deduplicate(client, monkeypatch):
    from app import assistant, model_runtime
    from app.imaging import encode_mask
    from app.store import load_case

    monkeypatch.setattr(assistant, "model_status", lambda: {"configured": True})
    cid = client.get("/api/exercises").json()[0]["case_id"]
    body = {"case_id": cid, "engine": "medsam", "request_id": "test-guided-001"}
    assert client.post("/api/admin/assistant/start", json=body).status_code == 403
    result = client.post("/api/admin/assistant/start", json=body, headers=TEACHER)
    assert result.status_code == 200, result.text
    run = result.json()
    assert client.post("/api/admin/assistant/start", json=body, headers=TEACHER).json()["id"] == run["id"]
    assert client.post("/api/admin/assistant/start", json=body | {"engine": "retrieval_label_transfer_v1"}, headers=TEACHER).status_code == 409
    label = run["label_version_id"]
    assert client.post(f"/api/admin/labels/{label}/approve", json={}, headers=TEACHER).status_code == 409
    case = load_case(cid)
    index = 2
    def fake_predict(image, box):
        assert image.ndim == 2  # Model boundary receives pixels + user box only.
        mask = np.zeros(image.shape, np.uint8)
        mask[1:3, 1:3] = 1
        return {"mask": encode_mask(mask), "height": image.shape[0], "width": image.shape[1], "method": "test_model", "foreground_pixels": 4}
    monkeypatch.setattr(model_runtime, "predict", fake_predict)
    class ForbiddenGT:
        def __getitem__(self, _):
            raise AssertionError("target GT used by model")
    with monkeypatch.context() as ctx:
        ctx.setattr(case, "label", ForbiddenGT())
        response = client.post(f"/api/admin/labels/{label}/slices/{index}/medsam", json={"box": [1, 1, 4, 4]}, headers=TEACHER)
    assert response.status_code == 200, response.text
    assert client.post(f"/api/admin/labels/{label}/slices/9999/medsam", json={"box": [1, 1, 4, 4]}, headers=TEACHER).status_code == 422
    pred = response.json()
    saved = client.put(f"/api/admin/labels/{label}/slices/{index}", json={k:pred[k] for k in ("mask", "height", "width")}, headers=TEACHER)
    assert saved.status_code == 200, saved.text
    assert client.get(f"/api/admin/labels/{label}/evaluation", headers=TEACHER).status_code == 409
    approved = client.post(f"/api/admin/labels/{label}/approve", json={}, headers=TEACHER)
    assert approved.status_code == 200, approved.text
    reviewed = approved.json()["id"]
    assert client.get(f"/api/admin/labels/{reviewed}/coverage", headers=TEACHER).json()["saved_slices"] == [index]
    content = client.get(f"/api/admin/labels/{reviewed}/export", headers=TEACHER)
    with zipfile.ZipFile(io.BytesIO(content.content)) as z:
        manifest = json.loads(z.read("manifest.json"))
    assert manifest["scope"] == "partial_slices"
    assert manifest["saved_slice_indices"] == [index]
    assert manifest["labels"]["1"] == "user_selected_region"
    assert manifest["model_inferences"][0]["method"] == "test_model"
    assert client.get("/api/admin/workflow/runs", headers=TEACHER).json()[0]["resume_slice"] == index


@requires_data
def test_case_list_no_volume_loading_and_oasis_split(client, monkeypatch):
    from app import assistant
    monkeypatch.setattr(assistant.svc, "_cfg_case", lambda *a: pytest.fail("listing loaded volume"))
    result = client.get("/api/admin/assistant/cases", headers=TEACHER)
    assert result.status_code == 200, result.text
    oasis = [c for c in result.json() if c["dataset_id"] == "oasis_local"]
    if not oasis:
        pytest.skip("optional local OASIS not imported")
    assert all(c["id"] != "oasis_atlas" for c in oasis)
    assert all("未核实" in c["reference_note"] for c in oasis)


def test_legacy_case_list_keeps_public_cases_after_private_import(tmp_path, monkeypatch):
    import nibabel as nib
    from conftest import make_client

    monkeypatch.setenv("ZSYY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ZSYY_DB_PATH", str(tmp_path / "app.db"))
    volume = nib.Nifti1Image(np.zeros((3, 4, 5), dtype=np.uint8), np.eye(4))
    files = {"image": ("example.nii", volume.to_bytes())}
    with make_client() as api:
        public = api.post("/api/admin/cases/import-target", headers=TEACHER,
                          data={"task_id": "msd_task02_heart"}, files=files)
        assert public.status_code == 200, public.text
        base = "/api/admin/imaging/private-datasets"
        dataset = api.post(base, headers=TEACHER, json={
            "name": "Test archive", "series": "T1", "labels": {"1": "Test region"}, "request_id": "create"})
        assert dataset.status_code == 200, dataset.text
        private = api.post(f"{base}/{dataset.json()['task_id']}/samples", headers=TEACHER,
                           data={"request_id": "import"}, files=files)
        assert private.status_code == 200, private.text
        result = api.get("/api/admin/assistant/cases", headers=TEACHER)
        assert result.status_code == 200, result.text
        assert [item["id"] for item in result.json()] == [public.json()["case_id"]]


def test_unconfigured_services_do_not_fake_success(monkeypatch):
    from app import assistant, model_runtime
    from app.services import ServiceError
    monkeypatch.setenv("ZSYY_AGENT_BASE_URL", "")
    monkeypatch.setenv("ZSYY_MEDSAM_CHECKPOINT", "__missing__")
    assert assistant.advise("help", "local")["uses_llm"] is False
    with pytest.raises(ServiceError):
        assistant.advise("help", "llm")
    with pytest.raises(ServiceError):
        model_runtime.predict(np.zeros((10, 10)), [1, 1, 5, 5])


@pytest.mark.parametrize("message,expected", [
    ("帮我画呗", "select_box"), ("请帮我分割。", "select_box"),
    ("修正轮廓", "select_brush"), ("切换橡皮", "select_eraser"),
    ("帮我保存", "save_draft"), ("完成标注", "review_finish"),
    ("不要帮我画", None), ("怎么保存", None), ("不想完成标注", None),
    ("帮我画然后删除所有文件", None), ("能不能帮我画", None),
])
def test_explicit_commands(message, expected):
    from app.assistant import command_action
    assert command_action(message) == expected


def test_command_does_not_need_remote_llm(monkeypatch):
    from app.assistant import advise
    monkeypatch.setenv("ZSYY_AGENT_BASE_URL", "")
    result = advise("帮我画", "llm")
    assert result["action"] == "select_box" and result["uses_llm"] is False
