"""Real whole-volume workflow on synthetic CT, plus weights-offline fallback."""
from contextlib import closing
from io import BytesIO

import nibabel as nib
import numpy as np
from fastapi import UploadFile

from app import db, method_registry, target_volume
from app.segmentation_methods import lung_threshold, ours_medsam2
from test_collab_v1 import API, backend, failure, frame, guard, login, ok, pixels, seed, settings


def _dispatch(client, admin, method_id):
    catalog = ok(client.get(API + "/datasets", headers=admin))["items"]
    dataset, = (d for d in catalog if any(m["method_id"] == method_id for m in d["methods"]))
    method, = (m for m in dataset["methods"] if m["method_id"] == method_id)
    project = ok(client.post(API + "/projects", headers=admin, json={
        "request_id": "project", "name": "整卷起稿", "dataset_id": dataset["dataset_id"],
        "task_id": dataset["task_id"], "method_id": method_id, "member_ids": ["student", "reviewer", "doctor"],
    }))
    path = API + "/projects/" + project["project_id"]
    sample, = ok(client.get(path + "/cases?assigned=false", headers=admin))["items"]
    assignment = ok(client.post(path + "/assignments", headers=admin, json={
        "request_id": "dispatch", "case_id": sample["case_id"],
        "student_id": "student", "reviewer_id": "reviewer", "doctor_id": "doctor",
    }))
    return API + "/assignments/" + assignment["assignment_id"], method


def _import_ct(settings, *, with_tissue=True):
    # Two separated air pockets in a synthetic cuboid, no paired reference or pretrained weights.
    volume = np.full((74, 70, 32), -980, dtype=np.float32)
    if with_tissue:
        volume.fill(60)
        volume[11:26, 15:55, 1:31] = -980
        volume[42:56, 15:55, 1:31] = -980
    image = nib.Nifti1Image(volume, np.eye(4))
    data = UploadFile(BytesIO(image.to_bytes()), filename="synthetic-ct.nii")
    with closing(db.connect(settings.db_path)) as conn:
        task = method_registry.task_for("thoracic_lungs_ct", conn)
        target_volume.register(data, task, conn, settings)


def _start_automatic(client, student, path):
    start = {"request_id": "auto", "method_id": lung_threshold.METHOD, "expected_lock_version": 0}
    response = ok(client.post(path + "/runs", headers=student, json=start))
    assert response["status"] == "queued" and response["version"] is None
    # TestClient waits for BackgroundTasks to finish. Replays still return the original receipt.
    assert ok(client.post(path + "/runs", headers=student, json=start)) == response
    return ok(client.get(path + "/runs/" + response["run_id"], headers=student))


def _manual_fallback(client, student, path):
    pending = ok(client.get(path, headers=student))
    assert pending["state"] == "assigned" and pending["lock_version"] == 0
    assert pending["version"] is None and not pending["snapshots"]
    manual = {"request_id": "manual", "method_id": "manual_drawing", "expected_lock_version": 0}
    ready = ok(client.post(path + "/runs", headers=student, json=manual))
    assert ready["status"] == "ready" and ready["version"]["revision"] == 0
    assert not pixels(frame(client, student, path))


def test_whole_volume_ct_inference_and_handoff(settings):
    passwords = seed(settings, preassigned=False)
    _import_ct(settings)
    with backend(settings) as client:
        admin = login(client, passwords, "admin")
        student = login(client, passwords, "student")
        path, method = _dispatch(client, admin, lung_threshold.METHOD)
        assert method["available"]
        run = _start_automatic(client, student, path)
        assert run["status"] == "ready", run
        draft = ok(client.get(path, headers=student))
        assert draft["method_id"] == lung_threshold.METHOD
        assert draft["version"] == run["version"] == draft["snapshots"][0]["version"]
        assert draft["version"]["revision"] == 0 and draft["lock_version"] == 1
        pos = dict(plane="axial", slice_index=15, label_value=1)
        view = frame(client, student, path, **pos)
        assert (view["width"], view["height"], view["total"]) == (74, 70, 32)
        mask = pixels(view)
        assert (35, 25) in mask and (35, 55) in mask and (35, 36) not in mask
        submit = dict(guard(draft), request_id="submit", action="submit")
        sent = ok(client.post(path + "/transitions", headers=student, json=submit))
        assert sent["state"] == "in_review" and sent["snapshots"][-1]["version"] == run["version"]
        reviewer = login(client, passwords, "reviewer")
        assert frame(client, reviewer, path, **pos) == view


def test_failed_inference_preserves_manual_option(settings):
    passwords = seed(settings, preassigned=False)
    _import_ct(settings, with_tissue=False)
    with backend(settings) as client:
        path, _ = _dispatch(client, login(client, passwords, "admin"), lung_threshold.METHOD)
        student = login(client, passwords, "student")
        run = _start_automatic(client, student, path)
        assert run["status"] == "failed" and run["version"] is None and run["reason"]
        _manual_fallback(client, student, path)


def test_unavailable_ours_keeps_manual_drawing(settings, monkeypatch):
    monkeypatch.setenv("ZSYY_OURS_PACKAGE", str(settings.data_dir / "missing-ours"))
    passwords = seed(settings, preassigned=False)
    with backend(settings) as client:
        path, method = _dispatch(client, login(client, passwords, "admin"), ours_medsam2.METHOD)
        assert not method["available"] and method["reason"]
        student = login(client, passwords, "student")
        start = {"request_id": "auto", "method_id": ours_medsam2.METHOD, "expected_lock_version": 0}
        failure(client.post(path + "/runs", headers=student, json=start), 503, "MODEL_UNAVAILABLE")
        _manual_fallback(client, student, path)
