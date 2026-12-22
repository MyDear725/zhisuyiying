"""First-round collaboration contract against an isolated, persistent FastAPI backend."""

from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings

API = "/api/collab/v1"
POS = {"plane": "coronal", "slice_index": 7, "label_value": 1}
REGION = {**POS, "box": [3, 4, 5, 6]}
PATCH = {"bbox": REGION["box"], "mask": "AQEBAQ=="}


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("ZSYY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ZSYY_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("ZSYY_FRONTEND_DIST", str(tmp_path / "no_dist"))
    return get_settings()


def seed(settings, *, preassigned=True):
    from app.collab.seed import seed_demo

    return seed_demo(settings, preassigned=preassigned)


def backend(settings):
    # app.main also constructs a default app at import time. Import after setting the temporary paths.
    from app.main import create_app

    return TestClient(create_app(settings))


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def failure(response, status, code=None):
    assert response.status_code == status, response.text
    error = response.json()
    assert error["code"] and error["detail"] and error["request_id"]
    if code:
        assert error["code"] == code
    return error


def login(client, passwords, user):
    body = {"username": user, "password": passwords[user]}
    session = ok(client.post(API + "/auth/login", json=body))
    headers = {"Authorization": "Bearer " + session["access_token"]}
    assert session["user"]["user_id"] == user
    assert ok(client.get(API + "/me", headers=headers)) == session["user"]
    return headers


def guard(assignment):
    return {
        "expected_lock_version": assignment["lock_version"],
        "label_version_id": assignment["version"]["label_version_id"],
        "expected_revision": assignment["version"]["revision"],
    }


def frame(client, headers, path, **params):
    return ok(client.get(path + "/frame", headers=headers, params=POS | params))


def pixels(view, field="mask"):
    raw = b64decode(view[field], validate=True)
    assert len(raw) == view["width"] * view["height"]
    assert set(raw) <= {0, 1}
    return {divmod(i, view["width"]) for i, value in enumerate(raw) if value}


def test_admin_assigns_once_and_student_starts_blank_draft(settings):
    passwords = seed(settings, preassigned=False)
    with backend(settings) as client:
        admin = login(client, passwords, "admin")
        student = login(client, passwords, "student")
        users = ok(client.get(API + "/users", headers=admin))["items"]
        assert {u["user_id"] for u in users} == {"admin", "student", "reviewer", "doctor"}
        failure(client.get(API + "/users", headers=student), 403)
        assert ok(client.get(API + "/datasets", headers=student)) == {"items": []}
        dataset, = ok(client.get(API + "/datasets", headers=admin))["items"]
        assert any(m["method_id"] == "manual_drawing" and m["available"] for m in dataset["methods"])
        project = {
            "request_id": "p-1", "name": "影像协作练习",
            "dataset_id": dataset["dataset_id"], "task_id": dataset["task_id"],
            "method_id": "manual_drawing", "member_ids": ["student", "reviewer", "doctor"],
        }
        projects = API + "/projects"
        failure(client.post(projects, headers=student, json=project), 403)
        created = ok(client.post(projects, headers=admin, json=project))
        assert ok(client.post(projects, headers=admin, json=project)) == created
        assert ok(client.get(projects, headers=student))["items"] == [created]
        assert ok(client.get(API + "/datasets", headers=student))["items"] == [dataset]
        path = projects + "/" + created["project_id"]
        cases = path + "/cases?assigned=false"
        sample, = ok(client.get(cases, headers=admin))["items"]
        assign = {"request_id": "a-1", "case_id": sample["case_id"], "student_id": "student",
                  "reviewer_id": "reviewer", "doctor_id": "doctor"}
        dispatch = path + "/assignments"
        failure(client.post(dispatch, headers=student, json=assign), 403)
        failure(client.post(dispatch, headers=admin, json=dict(assign, doctor_id="student")), 422)
        job = ok(client.post(dispatch, headers=admin, json=assign))
        assert job["state"] == "assigned" and job["version"] is None
        assert job["owner_id"] == "student" and job["lock_version"] == 0
        assert ok(client.post(dispatch, headers=admin, json=assign)) == job
        failure(client.post(dispatch, headers=admin, json=dict(assign, request_id="a-2")), 409, "CASE_ASSIGNED")
        assert ok(client.get(cases, headers=admin)) == {"items": []}
        inbox, = ok(client.get(API + "/assignments?mine=true&state=assigned", headers=student))["items"]
        assert inbox["assignment_id"] == job["assignment_id"]
        path = API + "/assignments/" + inbox["assignment_id"]
        start = {"request_id": "start-1", "method_id": "manual_drawing", "expected_lock_version": 0}
        run = ok(client.post(path + "/runs", headers=student, json=start))
        assert ok(client.post(path + "/runs", headers=student, json=start)) == run
        result = ok(client.get(path + "/runs/" + run["run_id"], headers=student))
        assert result["status"] == "ready" and result["version"]["revision"] == 0
        draft = ok(client.get(path, headers=student))
        assert draft["version"] == result["version"] and draft["lock_version"] == 1
        assert draft["state"] == "annotating" and draft["can_edit"]
        assert draft["allowed_actions"] == ["submit"]
        assert not pixels(frame(client, student, path))

        # A second project may assign the same case but must not expose the first project's volume.
        other = ok(client.post(projects, headers=admin, json=dict(project, name="对照练习", request_id="p-2")))
        dispatch2 = projects + "/" + other["project_id"] + "/assignments"
        second = ok(client.post(dispatch2, headers=admin, json=dict(assign, request_id="a-3")))
        path2 = API + "/assignments/" + second["assignment_id"]
        failure(client.post(path2 + "/runs", headers=student, json=start), 409, "IDEMPOTENCY_MISMATCH")
        ok(client.post(path2 + "/runs", headers=student, json=dict(start, request_id="start-2")))
        wrong = {**POS, "label_version_id": draft["version"]["label_version_id"], "view_revision": 0}
        assert client.get(path2 + "/frame", headers=student, params=wrong).status_code in (403, 404)


@pytest.fixture
def draft(settings):
    passwords = seed(settings)
    with backend(settings) as client:
        student = login(client, passwords, "student")
        assignment, = ok(client.get(API + "/assignments", headers=student))["items"]
        path = API + "/assignments/" + assignment["assignment_id"]
        yield client, passwords, student, path, assignment


def test_stage_visibility_session_and_legacy_demo_isolation(draft):
    client, passwords, student, path, assignment = draft
    teacher = {"X-Demo-Role": "teacher"}
    failure(client.get(API + "/me", headers=teacher), 401, "UNAUTHENTICATED")
    failure(client.get(API + "/users", headers=student | teacher), 403)
    assert client.get("/api/admin/imaging/tasks", headers=teacher).status_code in (401, 403, 404)
    version = assignment["version"]["label_version_id"]
    download = f"/api/admin/imaging/versions/{version}/export"
    assert client.get(download, headers=teacher).status_code in (401, 403, 404)
    edit = {**guard(assignment), **POS, "request_id": "brush", "manual_add": PATCH}
    ok(client.post(path + "/edits", headers=student, json=edit))
    for user in ("admin", "reviewer", "doctor"):
        headers = login(client, passwords, user)
        assert ok(client.get(API + "/assignments", headers=headers)) == {"items": []}
        assert client.get(path, headers=headers).status_code in (403, 404)
        assert client.get(path + "/frame", headers=headers | teacher, params=POS).status_code in (403, 404)
        # Knowledge of a successful request_id and body must not grant access to its receipt.
        assert client.post(path + "/edits", headers=headers, json=edit).status_code in (403, 404)
    assert ok(client.post(API + "/auth/logout", headers=student)) == {"ok": True}
    failure(client.get(path, headers=student), 401, "UNAUTHENTICATED")


def test_handoff_survives_app_restart_and_preserves_history(settings):
    passwords = seed(settings)
    with backend(settings) as client:
        student = login(client, passwords, "student")
        draft, = ok(client.get(API + "/assignments", headers=student))["items"]
        path = API + "/assignments/" + draft["assignment_id"]
        edit = {**guard(draft), **POS, "request_id": "edit-1", "manual_add": PATCH}
        changed = ok(client.post(path + "/edits", headers=student, json=edit))
        assert changed["version"]["revision"] == 1 and changed["lock_version"] == 1
        assert changed["resume"] == POS
        assert ok(client.post(path + "/edits", headers=student, json=edit)) == changed
        failure(client.post(path + "/edits", headers=student, json=dict(edit, label_value=2)),
                409, "IDEMPOTENCY_MISMATCH")
        stale = failure(client.post(path + "/edits", headers=student, json=dict(edit, request_id="stale")),
                        409, "STALE_REVISION")
        assert stale["current_revision"] == 1
        question = {**guard(changed), "request_id": "note-1", "kind": "question",
                    "location": REGION, "body": "这里的边界应该保留吗？"}
        bad = dict(question, request_id="bad", location=dict(REGION, box=[3, 4, 17, 6]))
        failure(client.post(path + "/notes", headers=student, json=bad), 422)
        noted = ok(client.post(path + "/notes", headers=student, json=question))
        assert noted["version"] == changed["version"] and noted["lock_version"] == 2
        assert ok(client.post(path + "/notes", headers=student, json=question)) == noted
        submit = {**guard(noted), "request_id": "submit-1", "action": "submit", "active_seconds": 18}
        handoff = path + "/transitions"
        stale = failure(client.post(handoff, headers=student, json=submit | guard(changed)),
                        409, "STALE_ASSIGNMENT")
        assert stale["current_lock_version"] == 2
        failure(client.post(handoff, headers=student, json=dict(submit, action="finalize")), 403)
        sent = ok(client.post(handoff, headers=student, json=submit))
        assert sent["state"] == "in_review" and sent["owner_id"] == "reviewer"
        assert sent["lock_version"] == 3 and not sent["can_edit"] and not sent["allowed_actions"]
        initial, final = sent["snapshots"]
        assert initial["stage"] == "initial" and initial["version"] == draft["version"]
        assert final["stage"] == "student" and final["version"] == changed["version"]
        assert final["parent_snapshot_id"] == initial["snapshot_id"] and final["active_seconds"] == 18

    # Rebuild the app against the same on-disk SQLite database, without reseeding.
    with backend(settings) as client:
        reviewer = login(client, passwords, "reviewer")
        inbox, = ok(client.get(API + "/assignments", headers=reviewer))["items"]
        assert inbox["assignment_id"] == draft["assignment_id"]
        received = ok(client.get(path, headers=reviewer))
        assert received["version"] == changed["version"] and received["snapshots"] == sent["snapshots"]
        note, = received["notes"]
        assert note["location"] == REGION and note["version"] == changed["version"]
        assert note["author_id"] == "student" and note["body"] == question["body"]
        previous = {"label_version_id": changed["version"]["label_version_id"], "view_revision": 0}
        assert not pixels(frame(client, reviewer, path, **previous))
        current = frame(client, reviewer, path, **dict(previous, view_revision=1), include_labels=True)
        assert pixels(current) == {(4, 3), (4, 4), (5, 3), (5, 4)}
        packed = b64decode(current["label_layers"]["1"])
        assert len(packed) == 32
        assert int.from_bytes(packed, "little") == sum(1 << (16 * y + x) for y, x in pixels(current))
        # The real 16³ RAS+ display flips rows and columns in each view.
        assert pixels(frame(client, reviewer, path, plane="axial", slice_index=11)) == {(8, 3), (8, 4)}
        assert pixels(frame(client, reviewer, path, plane="sagittal", slice_index=12)) == {(4, 8), (5, 8)}

        student = login(client, passwords, "student")
        assert ok(client.get(API + "/assignments", headers=student)) == {"items": []}
        assert ok(client.get(API + "/assignments?mine=false", headers=student))["items"] == [sent]
        assert ok(client.post(handoff, headers=student, json=submit)) == sent
        assert ok(client.post(path + "/edits", headers=student, json=edit)) == changed
        after = dict(edit | guard(sent), request_id="late")
        failure(client.post(path + "/edits", headers=student, json=after), 403)
        assert ok(client.get(path, headers=student)) == sent
        admin = login(client, passwords, "admin")
        query = {"mine": False, "project_id": draft["project_id"]}
        progress, = ok(client.get(API + "/assignments", params=query, headers=admin))["items"]
        assert progress["state"] == "in_review"
        assert not progress["notes"] and not progress["snapshots"] and progress["resume"] is None


def test_malformed_edits_and_protected_pixels_are_atomic(draft):
    client, _, student, path, assignment = draft
    edits = path + "/edits"
    base = guard(assignment) | POS
    for key, value in (("label_version_id", base["label_version_id"]), ("view_revision", 0)):
        failure(client.get(path + "/frame", params=POS | {key: value}, headers=student), 422)
    for i, patch in enumerate((
        {}, {"manual_add": dict(PATCH, mask="?!")},
        {"manual_add": dict(PATCH, mask="AQ==")},  # truncated
        {"manual_add": dict(PATCH, mask="AQEBAg==")},  # value 2
        {"manual_add": dict(PATCH, bbox=[15, 15, 17, 17])},
        {"manual_add": PATCH, "manual_remove": PATCH},
        {"manual_add": PATCH, "actor_id": "doctor"},
        {"manual_add": PATCH, "label_value": True},
    )):
        failure(client.post(edits, headers=student, json={**base, "request_id": f"bad-{i}", **patch}), 422)
    assert not pixels(frame(client, student, path))
    saved = ok(client.post(edits, headers=student, json={**base, "request_id": "add", "manual_add": PATCH}))
    assert saved["version"]["revision"] == 1
    # Two pixels conflict, two are free. Neither half may be written.
    mixed = {**guard(saved), **POS, "request_id": "mixed", "label_value": 2,
             "manual_add": dict(PATCH, bbox=[4, 4, 6, 6])}
    failure(client.post(edits, headers=student, json=mixed), 422, "PROTECTED_LABEL")
    other = frame(client, student, path, label_value=2)
    assert other["revision"] == 1 and not pixels(other)
    assert pixels(other, "protected_mask") == pixels(frame(client, student, path))
    remove = {**guard(saved), **POS, "request_id": "remove", "manual_remove": PATCH}
    removed = ok(client.post(edits, headers=student, json=remove))
    assert removed["version"]["revision"] == 2 and not pixels(frame(client, student, path))
    failure(client.post(edits, headers=student, json=dict(remove | guard(removed), request_id="noop")),
            422, "NO_CHANGE")


def test_new_strokes_do_not_move_or_rebind_the_original_question(draft):
    client, passwords, student, path, initial = draft
    note = {**guard(initial), "request_id": "n", "kind": "question",
            "location": REGION, "body": "这里需要补画吗？"}
    noted = ok(client.post(path + "/notes", headers=student, json=note))
    edit = {**guard(noted), **POS, "slice_index": 8, "request_id": "e", "manual_add": PATCH}
    changed = ok(client.post(path + "/edits", headers=student, json=edit))
    submit = {**guard(changed), "request_id": "s", "action": "submit"}
    ok(client.post(path + "/transitions", headers=student, json=submit))
    reviewer = login(client, passwords, "reviewer")
    a = ok(client.get(path, headers=reviewer))
    assert a["resume"]["slice_index"] == 8
    assert a["notes"][0]["location"] == REGION
    assert a["notes"][0]["version"] == initial["version"]
    assert a["snapshots"][-1]["version"] == changed["version"]
    assert len(pixels(frame(client, reviewer, path, slice_index=8))) == 4
    assert not pixels(frame(client, reviewer, path, slice_index=8, view_revision=0,
                            label_version_id=initial["version"]["label_version_id"]))


def test_concurrent_edits_and_duplicate_submit(draft):
    client, _, student, path, assignment = draft

    def race(endpoint, first, second):
        start = Barrier(2)

        def send(body):
            start.wait(timeout=10)
            return client.post(path + endpoint, headers=student, json=body)

        with ThreadPoolExecutor(max_workers=2) as pool:
            return sorted(pool.map(send, (first, second)), key=lambda r: r.status_code)

    edit = {**guard(assignment), **POS, "request_id": "one", "manual_add": PATCH}
    winner, loser = race("/edits", edit, dict(edit, request_id="two", slice_index=8))
    saved = ok(winner)
    failure(loser, 409, "STALE_REVISION")
    assert saved["version"]["revision"] == 1
    submit = {**guard(saved), "request_id": "submit", "action": "submit"}
    first, second = race("/transitions", submit, submit)
    assert ok(first) == ok(second)
    committed = ok(client.get(path, headers=student))
    assert committed["lock_version"] == 2
    assert [item["stage"] for item in committed["snapshots"]] == ["initial", "student"]


def test_write_rollback_keeps_pixels_ownership_and_receipts_consistent(draft, monkeypatch):
    from app.collab import receipts

    client, _, student, path, assignment = draft
    save = receipts.save

    def interrupted(*args, **kwargs):
        save(*args, **kwargs)
        raise RuntimeError("interrupted before commit")

    def retry(endpoint, body, prior):
        with monkeypatch.context() as patch:
            patch.setattr(receipts, "save", interrupted)
            with pytest.raises(RuntimeError, match="interrupted before commit"):
                client.post(path + endpoint, headers=student, json=body)
        assert ok(client.get(path, headers=student)) == prior
        result = ok(client.post(path + endpoint, headers=student, json=body))
        assert ok(client.get(path, headers=student)) == result
        return result

    edit = {**guard(assignment), **POS, "request_id": "brush", "manual_add": PATCH}
    saved = retry("/edits", edit, assignment)
    assert saved["version"]["revision"] == 1
    assert len(pixels(frame(client, student, path))) == 4
    submit = {**guard(saved), "request_id": "handoff", "action": "submit"}
    sent = retry("/transitions", submit, saved)
    assert sent["owner_id"] == "reviewer" and len(sent["snapshots"]) == 2
