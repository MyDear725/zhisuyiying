import gzip
import io
import json
import zipfile

import nibabel as nib
import numpy as np
import pytest

from conftest import TEACHER, requires_data


@requires_data
def test_annotation_flow_export_and_gt_isolation(client, monkeypatch):
    from app.store import load_case

    case_id = client.get("/api/exercises").json()[0]["case_id"]
    body = {"case_id": case_id, "instruction": "生成海马候选标签"}
    assert client.post("/api/admin/workflow/plan", json=body).status_code == 403
    assert client.post("/api/admin/workflow/plan", json=body | {"method": "bi_jros"}, headers=TEACHER).status_code == 409
    r = client.post("/api/admin/workflow/plan", json=body, headers=TEACHER)
    assert r.status_code == 200, r.text
    run = r.json()
    assert run["status"] == "planned"
    case = load_case(case_id)
    class ForbiddenGT:
        def __array__(self, *args, **kwargs):
            raise AssertionError("generation accessed target GT")
        def __getitem__(self, item):
            raise AssertionError("generation accessed target GT")
    # Cached case remains shared: touching target label during generation fails.
    with monkeypatch.context() as m:
        m.setattr(case, "label", ForbiddenGT())
        result = client.post(f"/api/admin/workflow/runs/{run['id']}/execute", headers=TEACHER)
    assert result.status_code == 200, result.text
    lv_id = result.json()["label_version_id"]
    assert result.json()["status"] == "awaiting_review"
    assert client.post(f"/api/admin/workflow/runs/{run['id']}/execute", headers=TEACHER).status_code == 409
    evaluated = client.get(f"/api/admin/labels/{lv_id}/evaluation", headers=TEACHER)
    assert evaluated.status_code == 200
    assert 0 <= evaluated.json()["dice"] <= 1
    approved = client.post(f"/api/admin/labels/{lv_id}/approve", json={"note": "测试复核"}, headers=TEACHER)
    assert approved.status_code == 200
    reviewed_id = approved.json()["id"]
    history = client.get("/api/admin/workflow/runs", headers=TEACHER).json()
    assert history[0]["status"] == "reviewed"
    assert history[0]["reviewed_label_id"] == reviewed_id
    assert client.get(f"/api/admin/labels/{reviewed_id}/export").status_code == 403
    response = client.get(f"/api/admin/labels/{reviewed_id}/export", headers=TEACHER)
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        name = next(n for n in archive.namelist() if n.endswith(".nii.gz"))
        image = nib.Nifti1Image.from_bytes(gzip.decompress(archive.read(name)))
        assert image.shape == tuple(case.meta["orig_shape"])
        np.testing.assert_allclose(image.affine, case.meta["orig_affine"], atol=1e-5)
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["label"]["parent_id"] == lv_id
        # Round-trip through existing importer proves export/import agree on space.
        imported = client.post(f"/api/admin/cases/{case_id}/candidates/import", headers=TEACHER,
                               files={"file": (name, archive.read(name), "application/gzip")})
        assert imported.status_code == 200, imported.text
        score = client.get(f"/api/admin/labels/{imported.json()['id']}/evaluation", headers=TEACHER).json()
        assert score["dice"] == evaluated.json()["dice"]


@requires_data
def test_failed_run_is_persisted(client, monkeypatch):
    from app import services
    def fail(*args):
        raise RuntimeError("test model unavailable")
    monkeypatch.setattr(services, "generate_candidate", fail)
    cid = client.get("/api/exercises").json()[0]["case_id"]
    run = client.post("/api/admin/workflow/plan", json={"case_id": cid}, headers=TEACHER).json()
    assert client.post(f"/api/admin/workflow/runs/{run['id']}/execute", headers=TEACHER).status_code == 503
    result = client.get("/api/admin/workflow/runs", headers=TEACHER).json()[0]
    assert result["status"] == "failed" and "test model unavailable" in result["error"]


@pytest.mark.parametrize("plane", ["sagittal", "coronal", "axial"])
def test_export_preserves_flipped_and_permuted_space(plane, monkeypatch):
    from app import workflow
    from app.store import CaseVolume
    from app.imaging import extract_slice
    raw = (np.arange(5 * 7 * 9).reshape(5, 7, 9) % 3 == 0).astype(np.uint8)
    affine = np.array([[0, -2, 0, 40], [0, 0, 3, -10], [-1, 0, 0, 20], [0, 0, 0, 1]], float)
    original = nib.Nifti1Image(raw, affine)
    canonical = nib.as_closest_canonical(original)
    vol = np.asarray(canonical.dataobj)
    case = CaseVolume("test", vol.astype(float), vol, {"canonical_affine": canonical.affine.tolist(),
                      "orig_affine": affine.tolist(), "orig_shape": list(raw.shape)})
    lv = {"parent_id": None, "method": "test", "id": 9, "case_id": "test", "plane": plane, "source": "auto_candidate", "review_status": "pending", "storage": "db_slices"}
    monkeypatch.setattr(workflow.svc, "_cfg_case", lambda *args: {"training_target": {"name": "test"}})
    monkeypatch.setattr(workflow, "load_case", lambda _: case)
    monkeypatch.setattr(workflow.svc, "get_label_version", lambda *args: lv)
    monkeypatch.setattr(workflow.svc, "label_info", lambda x: x)
    monkeypatch.setattr(workflow.svc, "label_mask", lambda c, s, l, i: extract_slice(vol, plane, i))
    class Conn:
        def execute(self, sql, params):
            if "COUNT" in sql:
                class Count:
                    def fetchone(self):
                        return [workflow.n_slices(vol.shape, plane)]
                return Count()
            return []
    data = workflow.export_label(Conn(), None, 9)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        result = nib.Nifti1Image.from_bytes(gzip.decompress(archive.read("test_label_9.nii.gz")))
        np.testing.assert_array_equal(result.dataobj, raw)
        np.testing.assert_allclose(result.affine, affine)
