"""Doctor corrections, opinions and repeated handoffs, on a temporary synthetic MRI."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from app import db
from app.collab import receipts
from test_collab_v1 import API, PATCH, POS, REGION, backend, draft, failure, frame, guard, login, ok, pixels, settings


def _sign(client, path, who, a, action, **extra):
    body = guard(a) | dict(action=action, request_id=action + str(a["lock_version"])) | extra
    return client.post(path + "/transitions", headers=who, json=body)


def _draw(client, path, who, a, index):
    body = guard(a) | POS | dict(slice_index=index, manual_add=PATCH, request_id="draw" + str(index))
    return client.post(path + "/edits", headers=who, json=body)


def test_doctor_correction_return_and_final_signature(draft, settings, monkeypatch):
    client, users, student, path, a = draft
    reviewer, doctor = (login(client, users, u) for u in ("reviewer", "doctor"))
    first = ok(_draw(client, path, student, a, 7))
    note = guard(first) | dict(request_id="question", kind="question", location=REGION, body="此处是否漏标？")
    noted = ok(client.post(path + "/notes", headers=student, json=note))
    signed = ok(_sign(client, path, student, noted, "submit"))
    assert ok(client.get(path, headers=reviewer))["notes"] == noted["notes"]
    failure(_sign(client, path, reviewer, signed, "return_reviewer", reason="越权"), 403)
    reviewed = ok(_draw(client, path, reviewer, signed, 8))
    sent = ok(_sign(client, path, reviewer, reviewed, "send_doctor"))
    changed = ok(_draw(client, path, doctor, sent, 9))
    assert changed["can_edit"] and changed["version"]["revision"] == 3
    assert ok(client.get(path, headers=reviewer)) == sent
    assert not pixels(frame(client, reviewer, path, slice_index=9))
    assert not pixels(frame(client, student, path, slice_index=8))

    def send_back(**extra):
        attrs = {"reason": "请复查第十片边界", "location": REGION | {"slice_index": 9}}
        return _sign(client, path, doctor, changed, "return_reviewer", **(attrs | extra))

    failure(send_back(reason="  "), 422, "INVALID_REQUEST")
    failure(send_back(location=REGION | {"box": [0, 0, 17, 16]}), 422, "INVALID_REGION")
    failure(send_back(expected_revision=2), 409, "STALE_REVISION")
    failure(send_back(expected_lock_version=1), 409, "STALE_ASSIGNMENT")
    assert ok(client.get(path, headers=doctor)) == changed

    def interrupted(*args):
        raise RuntimeError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(receipts, "save", interrupted)
        with pytest.raises(RuntimeError, match="interrupted"):
            send_back()
    assert ok(client.get(path, headers=doctor)) == changed
    returned = ok(send_back())
    assert returned == ok(send_back())
    failure(send_back(reason="另一条意见"), 409, "IDEMPOTENCY_MISMATCH")
    assert returned["state"] == "in_review" and returned["owner_id"] == "reviewer"
    assert returned["lock_version"] == changed["lock_version"] + 1
    assert not returned["can_edit"] and not returned["allowed_actions"]
    failure(_draw(client, path, doctor, returned, 10), 403)
    failure(_sign(client, path, doctor, returned, "finalize"), 403)

    # A process restart must preserve the version, box and the next actor.
    with backend(settings) as fresh:
        reviewer = login(fresh, users, "reviewer")
        received, = ok(fresh.get(API + "/assignments", headers=reviewer))["items"]
        assert received["can_edit"] and received["resume"] == POS | {"slice_index": 9}
        question, opinion = received["notes"]
        assert question == noted["notes"][0]
        assert opinion["kind"] == "return" and opinion["author_id"] == "doctor"
        assert opinion["location"] == REGION | {"slice_index": 9} and opinion["body"] == "请复查第十片边界"
        assert opinion["version"] == received["snapshots"][-1]["version"] == changed["version"]
        revised = ok(_draw(fresh, path, reviewer, received, 10))
        assert not pixels(frame(fresh, doctor, path, slice_index=10))
        again = ok(_sign(fresh, path, reviewer, revised, "send_doctor"))
        failure(_draw(fresh, path, doctor, changed, 11), 409, "STALE_ASSIGNMENT")
        final_edit = ok(_draw(fresh, path, doctor, again, 11))
        final = ok(_sign(fresh, path, doctor, final_edit, "finalize"))
        assert final["state"] == "finalized" and final["owner_id"] is None
        snapshots = final["snapshots"]
        assert [s["stage"] for s in snapshots] == ["initial", "student", "reviewer", "return", "reviewer", "doctor"]
        assert [s["version"]["revision"] for s in snapshots] == list(range(6))
        assert all(s["parent_snapshot_id"] == p["snapshot_id"] for p, s in zip(snapshots, snapshots[1:]))
        assert pixels(frame(fresh, doctor, path, slice_index=11))
        vid = final["version"]["label_version_id"]
        assert not pixels(frame(fresh, doctor, path, slice_index=11, label_version_id=vid, view_revision=4))
        student_copy = ok(fresh.get(path, headers=student))
        for key in ("snapshots", "version", "notes"):
            assert student_copy[key] == signed[key]
        failure(fresh.get(path + "/frame", headers=student,
                          params=POS | dict(label_version_id=vid, view_revision=2)), 404)
        for who in (doctor, reviewer, student):
            failure(_draw(fresh, path, who, final, 12), 403)
        failure(_sign(fresh, path, doctor, final, "return_reviewer", reason="过期"), 403)
        with closing(db.connect(settings.db_path)) as conn:
            assert conn.execute("SELECT completed FROM imaging_versions WHERE id=?", (vid,)).fetchone()[0] == 1


def test_draft_return_notes_and_repeated_round_without_pixel_changes(draft):
    client, users, student, path, a = draft
    reviewer, doctor = (login(client, users, u) for u in ("reviewer", "doctor"))
    signed = ok(_sign(client, path, student, a, "submit"))
    sent = ok(_sign(client, path, reviewer, signed, "send_doctor"))
    note = guard(sent) | dict(request_id="draft", kind="return", location=REGION, body="请确认边缘")
    failure(client.post(path + "/notes", headers=reviewer, json=note), 403)
    with_note = ok(client.post(path + "/notes", headers=doctor, json=note))
    assert not ok(client.get(path, headers=reviewer))["notes"]
    ids = [with_note["notes"][0]["note_id"]]
    details = dict(reason=note["body"], note_ids=ids)
    returned = ok(_sign(client, path, doctor, with_note, "return_reviewer", **details))
    assert returned["notes"] == with_note["notes"]
    assert ok(client.get(path, headers=reviewer))["notes"] == returned["notes"]
    assert not ok(client.get(path, headers=student))["notes"]
    again = ok(_sign(client, path, reviewer, returned, "send_doctor"))
    assert again["version"] == sent["version"]
    failure(_sign(client, path, doctor, again, "return_reviewer", **details), 422)
    whole = ok(_sign(client, path, doctor, again, "return_reviewer", reason="请复核整片"))
    assert whole["notes"][-1]["location"] == POS | {"box": [0, 0, 16, 16]}
    assert whole["snapshots"][-1]["stage"] == "return"


def test_concurrent_finalize_and_return_sign_only_once(draft):
    client, users, student, path, a = draft
    reviewer, doctor = (login(client, users, u) for u in ("reviewer", "doctor"))
    signed = ok(_sign(client, path, student, a, "submit"))
    sent = ok(_sign(client, path, reviewer, signed, "send_doctor"))
    start = Barrier(2)

    def sign(action):
        start.wait(timeout=10)
        attrs = dict(reason="请核对", location=REGION) if action == "return_reviewer" else {}
        return _sign(client, path, doctor, sent, action, **attrs)

    with ThreadPoolExecutor(max_workers=2) as pool:
        winner, loser = sorted(pool.map(sign, ("return_reviewer", "finalize")), key=lambda r: r.status_code)
    saved = ok(winner)
    failure(loser, 403)
    assert saved == ok(client.get(path, headers=doctor))
    assert saved["lock_version"] == sent["lock_version"] + 1 and len(saved["snapshots"]) == 4
    assert len(saved["notes"]) == (1 if saved["state"] == "in_review" else 0)
