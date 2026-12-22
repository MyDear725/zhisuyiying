"""Integrated workbench. Only generated CT data is used."""
from contextlib import closing
from io import BytesIO
from zipfile import ZipFile

from fastapi.testclient import TestClient

from app import db, platform
from app.segmentation_methods import lung_threshold
from test_collab_automatic import _dispatch, _import_ct, _start_automatic
from test_collab_v1 import API, failure, guard, login, ok, settings


def test_platform_catalog_isolation_and_signed_export(settings):
    from app.main import create_app

    users = platform.provision(settings)
    assert not platform.provision(settings)
    with TestClient(create_app(settings, integrated=True)) as client:
        # Simulate a new import while the server is already running.
        _import_ct(settings)
        admin, student, reviewer, doctor = [
            login(client, users, name) for name in ("admin", "student", "reviewer", "doctor")
        ]
        private = "/api/admin/imaging/tasks"
        forged = {"X-Demo-Role": "teacher"}
        assert client.get(private, headers=forged).status_code == 401
        for headers in (student, reviewer, doctor):
            assert client.get(private, headers=headers | forged).status_code == 403
            assert client.get("/api/datasets", headers=headers).status_code == 403
        assert not ok(client.get(private, headers=admin))["runs"]
        path, _ = _dispatch(client, admin, lung_threshold.METHOD)
        assert _start_automatic(client, student, path)["status"] == "ready"
        job = ok(client.get(path, headers=student))
        endpoint = path.replace(API, "/api/platform/v1")
        preview = guard(job) | dict(plane="axial", slice_index=16, label_value=1,
                                    box=[12, 12, 45, 45], intent="reshape")
        for headers in (doctor, reviewer, admin):
            failure(client.get(endpoint + "/surface?source=image", headers=headers), 403)
            failure(client.post(endpoint + "/preview", json=preview, headers=headers), 403)
        failure(client.post(endpoint + "/preview", json=preview | {"mode": "vision"}, headers=student), 422)
        failure(client.get(endpoint + "/surface?source=version&label_version_id=999&view_revision=0",
                           headers=student), 404)
        assert ok(client.post(endpoint + "/preview", json=preview, headers=student))["base_revision"] == 0
        assert ok(client.get(path, headers=student)) == job
        assert not ok(client.get(private, headers=admin))["runs"]

        def transition(actor, action, before):
            return client.post(path + "/transitions", headers=actor,
                               json=guard(before) | dict(request_id=action, action=action))

        submitted = ok(transition(student, "submit", job))
        assert not ok(client.get(API + "/assignments?mine=false", headers=doctor))["items"]
        failure(transition(reviewer, "finalize", submitted), 403)
        failure(transition(reviewer, "send_doctor", job), 409)
        failure(client.post(endpoint + "/preview", json=preview, headers=student), 403)
        sent = ok(transition(reviewer, "send_doctor", submitted))
        assert sent == ok(transition(reviewer, "send_doctor", submitted))
        assert sent["state"] == "in_final"
        failure(client.get(endpoint + "/export", headers=doctor), 403)
        doctor_copy = ok(client.get(path, headers=doctor))
        assert doctor_copy["allowed_actions"] == ["finalize"]
        final = ok(transition(doctor, "finalize", doctor_copy))
        assert final["state"] == "finalized" and not final["allowed_actions"]
        assert [s["stage"] for s in final["snapshots"]] == ["initial", "student", "reviewer", "doctor"]
        assert final["version"] == job["version"]
        assert not ok(client.get(API + "/assignments", headers=doctor))["items"]
        assert ok(client.get(API + "/assignments?mine=false&state=finalized", headers=doctor))["items"] == [final]
        for headers in (student, reviewer, admin):
            failure(client.get(endpoint + "/export", headers=headers), 403)
        archive = client.get(endpoint + "/export", headers=doctor)
        assert archive.status_code == 200
        with ZipFile(BytesIO(archive.content)) as z:
            assert any(name.endswith(".nii.gz") for name in z.namelist())
        with closing(db.connect(settings.db_path)) as conn:
            assert not conn.execute("SELECT 1 FROM imaging_versions").fetchone()
            assert not conn.execute("SELECT 1 FROM collab_users").fetchone()
        ok(client.post(API + "/auth/logout", headers=admin))
        assert client.get(private, headers=admin).status_code == 401


def test_reviewer_agent_edits_signed_revisions_and_permissions(settings, monkeypatch):
    from app.main import create_app
    from app.review_agent import vision
    from test_collab_v1 import frame, pixels

    users = platform.provision(settings)
    calls = []

    def fake_provider(message, context, image, target, box, neighbors, regions, **kwargs):
        calls.append(message)
        assert image.shape == target.shape and len(neighbors) == 2
        return dict(action="widen", reply="检查边界", model="test", views=[],
                    edit_plan=dict(operation="expand", direction="all", bbox=box, component_ids=[],
                                   radius_px=1, region_ids=[], reason="测试"))

    monkeypatch.setattr(vision, "ask_about_slice", fake_provider)
    with TestClient(create_app(settings, integrated=True)) as client:
        _import_ct(settings)
        admin, student, reviewer, doctor = [login(client, users, u) for u in ("admin","student","reviewer","doctor")]
        path, _ = _dispatch(client, admin, lung_threshold.METHOD)
        _start_automatic(client, student, path)
        job = ok(client.get(path, headers=student))
        endpoint = path.replace(API, "/api/platform/v1")
        policy = "/api/platform/v1/projects/" + job["project_id"] + "/vision"
        signed = ok(client.post(path+"/transitions", headers=student, json=guard(job) | dict(action="submit", request_id="sign")))
        received = ok(client.get(path, headers=reviewer))
        assert received["can_edit"] and not signed["can_edit"]
        loc = dict(plane="axial", slice_index=16, label_value=1)
        question = guard(received) | loc | dict(box=[12, 12, 45, 45], message="加宽一像素", consent_external=True)
        failure(client.post(endpoint+"/ask", headers=reviewer, json=question), 403)
        failure(client.post(policy, headers=reviewer, json={"enabled": True}), 403)
        assert ok(client.post(policy, headers=admin, json={"enabled": True}))["external_allowed"]
        failure(client.post(endpoint+"/ask", headers=reviewer, json=question | {"consent_external": False}), 403)
        failure(client.post(endpoint+"/ask", headers=student, json=question), 403)
        assert not calls
        response = ok(client.post(endpoint+"/ask", headers=reviewer, json=question))
        assert response["preview"]["regions"] and calls == ["加宽一像素"]
        assert ok(client.get(path, headers=reviewer)) == received
        before = pixels(frame(client, reviewer, path, **loc))
        region = response["preview"]["regions"][0]
        edit = guard(received) | loc | dict(request_id="agent", manual_add={"bbox": region["bbox"], "mask": region["add_mask"]})
        failure(client.post(path+"/edits", headers=student, json=edit), 403)
        updated = ok(client.post(path+"/edits", headers=reviewer, json=edit))
        assert updated["version"]["revision"] == 1 and updated["can_edit"]
        assert ok(client.post(path+"/edits", headers=reviewer, json=edit)) == updated
        assert pixels(frame(client, reviewer, path, **loc)) > before
        assert pixels(frame(client, student, path, **loc)) == before
        assert ok(client.get(path, headers=student))["version"] == signed["version"]
        assert len(ok(client.get(endpoint+"/history", headers=student))["history"]) == 1
        assert len(ok(client.get(endpoint+"/history", headers=reviewer))["history"]) == 2
        failure(client.post(endpoint+"/ask", headers=reviewer, json=question), 409)
        assert len(calls) == 1
        failure(client.post(path+"/transitions", headers=reviewer, json=guard(received) |
                            dict(request_id="stale",action="send_doctor")), 409)
        restore = guard(updated) | loc | dict(request_id="restore", revision=0)
        restored = ok(client.post(endpoint+"/restore", headers=reviewer, json=restore))
        assert restored["version"]["revision"] == 2 and pixels(frame(client, reviewer, path, **loc)) == before
        sent = ok(client.post(path+"/transitions", headers=reviewer, json=guard(restored) |
                              dict(request_id="second",action="send_doctor")))
        assert not sent["can_edit"]
        assert [s["version"]["revision"] for s in sent["snapshots"]] == [0,0,2]
        for actor in (reviewer, doctor):
            failure(client.post(path+"/edits", headers=actor, json=edit | guard(sent) | {"request_id":"late"}),403)
        ok(client.post(endpoint+"/preview", headers=doctor, json=guard(sent) | loc |
                       dict(box=question["box"],intent="reshape")))
        assert not ok(client.get(path, headers=doctor))["can_edit"]
        ok(client.post(policy, headers=admin, json={"enabled":False}))
        failure(client.post(endpoint+"/ask", headers=doctor, json=question | guard(sent)),403)
