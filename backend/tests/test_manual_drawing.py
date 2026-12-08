import gzip
import io
import json
from zipfile import ZipFile

import nibabel as nib
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import method_registry
from app.config import get_settings
from app.imaging import decode_mask, encode_mask
from app.main import create_app


API = "/api/admin"
DRAFTS = API + "/imaging/manual-drafts"


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("ZSYY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ZSYY_DB_PATH", str(tmp_path / "db.sqlite"))
    client = TestClient(create_app(get_settings()), headers={"X-Demo-Role": "teacher"})
    img = nib.Nifti1Image(np.zeros((11, 12, 8), np.float32), np.eye(4))
    task = "amos_ct"
    uploaded = client.post(API + "/cases/import-target", data={"task_id": task},
                           files={"image": ("demo.nii", img.to_bytes())})
    uploaded.raise_for_status()
    return client, {"task_id": task, "case_id": uploaded.json()["case_id"]}


def patch(box):
    x, y, r, b = box
    return {"bbox": box, "mask": encode_mask(np.ones((b-y, r-x), np.uint8))}


def frame(client, context, vid, label=1, plane="axial", index=3):
    res = client.get(API + "/imaging/frame", params=context | {
        "label_version_id": vid, "plane": plane, "slice_index": index, "label_value": label})
    res.raise_for_status()
    data = res.json()
    return {k: decode_mask(data[k], data["height"], data["width"])
            for k in ("mask", "initial_mask", "manual_coverage_mask")}


def test_independent_blank_draft_and_exact_brush_history(session, monkeypatch):
    api, ctx = session
    monkeypatch.setattr(method_registry, "run_method", lambda *a: pytest.fail("ran a model"))
    request = ctx | {"request_id": "blank"}
    first = api.post(DRAFTS, json=request)
    assert first.status_code == 200, first.text
    record = first.json()
    vid = record["label_version_id"]
    path = API + f"/imaging/versions/{vid}"
    edits = path + "/manual-edits"
    assert record["method_id"] == "manual_drawing" and record["revision"] == 0
    assert record["coverage"]["scope"] == "manual" and record["coverage"]["target_ids"] == []
    assert 2 in record["metadata"]["editable_label_ids"]
    assert not any(a.any() for a in frame(api, ctx, vid).values())
    assert api.post(DRAFTS, json=request | {"request_id": "another"}).json()["label_version_id"] != vid
    body = {"expected_revision": 0, "plane": "axial", "slice_index": 3, "label_value": 1,
            "request_id": "paint", "manual_add": patch([2, 4, 5, 6])}
    saved = api.post(edits, json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["revision"] == 1 and saved.json()["edit_id"]
    assert api.post(edits, json=body).json() == saved.json()
    assert api.post(DRAFTS, json=request).json() == record
    assert api.post(edits, json=body | {"label_value": 2}).status_code == 409
    assert api.post(edits, json=body | {"request_id": "stale"}).status_code == 409
    assert frame(api, ctx, vid)["mask"].sum() == 6
    second = body | {"expected_revision": 1, "label_value": 2, "request_id": "paint2",
                     "manual_add": patch([3, 4, 6, 6])}
    assert api.post(edits, json=second).json()["revision"] == 2
    assert frame(api, ctx, vid)["mask"].sum() == 6
    assert frame(api, ctx, vid, 2)["mask"].sum() == 2
    assert frame(api, ctx, vid, index=4)["manual_coverage_mask"].sum() == 0
    assert not frame(api, ctx, vid)["initial_mask"].any()
    removed = body | {"expected_revision": 2, "request_id": "erase",
                      "manual_remove": patch([2, 4, 3, 5])}
    removed.pop("manual_add")
    assert api.post(edits, json=removed).json()["revision"] == 3
    assert frame(api, ctx, vid)["mask"].sum() == 5
    assert frame(api, ctx, vid)["manual_coverage_mask"].sum() == 6
    with ZipFile(io.BytesIO(api.get(path + "/export").content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["coverage"]["scope"] == "manual"
        target = nib.Nifti1Image.from_bytes(gzip.decompress(archive.read("labels.nii.gz")))
        assert np.count_nonzero(target.dataobj) == 7
        cov = nib.Nifti1Image.from_bytes(gzip.decompress(archive.read(manifest["manual_coverage_files"]["1"])))
        assert cov.get_fdata().sum() == 6
    restore = api.post(path + "/restore", json={"request_id": "restore", "revision": 1, "expected_revision": 3})
    assert restore.json()["revision"] == 4
    assert frame(api, ctx, vid)["manual_coverage_mask"].sum() == 6
    assert frame(api, ctx, vid, 2)["manual_coverage_mask"].sum() == 0
    assert api.post(path + "/finish", json={"expected_revision": 4}).json()["completed"]
    assert api.post(edits, json=body | {"expected_revision": 4, "request_id": "locked"}).status_code == 409
    fork = api.post(path + "/reopen", json={"request_id": "fork"}).json()["label_version_id"]
    assert frame(api, ctx, fork)["manual_coverage_mask"].sum() == 6
    assert sum(frame(api, ctx, fork, plane="coronal", index=i)["manual_coverage_mask"].sum()
               for i in range(12)) == 6


def test_manual_edits_on_independent_model_volume(session, monkeypatch):
    api, ctx = session
    monkeypatch.setattr(method_registry.pretrained, "availability", lambda *args: None)
    def result(case, task, method):
        arr = np.zeros(case.image.shape, np.uint8)
        arr[0] = 2
        return arr, {}
    monkeypatch.setattr(method_registry.pretrained, "predict", result)
    job = ctx | {"method_id": "totalsegmentator_ct", "request_id": "model"}
    api.post(API + "/segmentation/whole-volume-runs", json=job).raise_for_status()
    vid = api.get(API + "/segmentation/runs/model").json()["label_version_id"]
    edits = API + f"/imaging/versions/{vid}/manual-edits"
    body = {"expected_revision": 0, "plane": "axial", "slice_index": 3, "label_value": 1,
            "request_id": "draw", "manual_add": patch([3, 3, 5, 5])}
    assert api.post(edits, json=body).status_code == 200
    assert frame(api, ctx, vid)["mask"].sum() == 4
    assert not frame(api, ctx, vid)["initial_mask"].any()
    assert frame(api, ctx, vid, 2)["mask"].sum() == 12


def test_invalid_hand_drawing_has_no_side_effects(session):
    api, ctx = session
    response = api.post(DRAFTS, json=ctx | {"request_id": "empty"})
    assert response.status_code == 200, response.text
    vid = response.json()["label_version_id"]
    edits = API + f"/imaging/versions/{vid}/manual-edits"
    body = {"expected_revision": 0, "plane": "axial", "slice_index": 3, "label_value": 1, "request_id": "draw"}
    for changes in ({}, {"manual_add": {"bbox": [2, 1, 4, 3], "mask": "AAAA"}},
                    {"manual_add": patch([0, 0, 13, 4])}, {"manual_add": patch([1, 1, 2, 2]), "label_value": 50},
                    {"manual_add": patch([1, 1, 2, 2]), "slice_index": 9}):
        assert api.post(edits, json=body | changes).status_code == 422
    hist = api.get(API + f"/imaging/versions/{vid}/history").json()["history"]
    assert [entry["revision"] for entry in hist] == [0]


def test_eraser_confirms_background_and_score_excludes_unseen_pixels(session, tmp_path):
    api, ctx = session
    record = api.post(DRAFTS, json=ctx | {"request_id": "blank"}).json()
    vid = record["label_version_id"]
    path = API + f"/imaging/versions/{vid}"
    brush = {"expected_revision": 0, "plane": "axial", "slice_index": 3, "label_value": 1,
             "request_id": "confirm", "manual_remove": patch([2, 4, 5, 6])}
    assert api.post(path + "/manual-edits", json=brush).json()["revision"] == 1
    assert frame(api, ctx, vid)["mask"].sum() == 0
    assert frame(api, ctx, vid)["manual_coverage_mask"].sum() == 6
    entry = api.get(path + "/history").json()["history"][0]
    assert entry["source"] == "manual_drawing" and not entry.get("propagatable")
    ref = tmp_path / "evaluation" / ctx["task_id"]
    ref.mkdir(parents=True)
    nib.save(nib.Nifti1Image(np.ones((11, 12, 8), np.uint8), np.eye(4)), ref / (ctx["case_id"] + ".nii.gz"))
    for idx, expected in [(3, 6), (4, 0)]:
        body = ctx | {"label_version_id": vid, "expected_revision": 1, "plane": "axial", "slice_index": idx,
                      "label_value": 1, "box": [1, 2, 8, 9], "intent": "add"}
        proposal = api.post(API + "/corrections/preview", json=body)
        proposal.raise_for_status()
        score = api.post(API + "/corrections/score", json={
            "preview_id": proposal.json()["preview_id"], "expected_revision": 1,
            "accepted_region_ids": []}).json()
        assert score["available"] is bool(expected)
        if expected:
            assert score["evaluated_pixels"] == expected
            assert score["counts"]["after"]["fn"] == expected


def test_simultaneous_brush_requests_commit_once(session):
    from concurrent.futures import ThreadPoolExecutor
    api, ctx = session
    blank = ctx | {"request_id": "concurrent-blank"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = list(pool.map(lambda _: api.post(DRAFTS, json=blank).json(), range(2)))
    assert runs[0] == runs[1] and runs[0]["label_version_id"]
    path = API + f"/imaging/versions/{runs[0]['label_version_id']}"
    body = {"expected_revision": 0, "plane": "axial", "slice_index": 3, "label_value": 1,
            "request_id": "concurrent-drawing", "manual_add": patch([2, 4, 5, 6])}
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: api.post(path + "/manual-edits", json=body).json(), range(2)))
    assert replies[0] == replies[1] and replies[0]["revision"] == 1
    assert len(api.get(path + "/history").json()["history"]) == 2
