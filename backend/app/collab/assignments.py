"""Assignment visibility, immutable review snapshots and atomic handoffs."""
import json
from uuid import uuid4

from .. import db, imaging_workspace as ws
from ..imaging import n_slices
from . import imaging, receipts
from .errors import fail, not_found, require_access

# Older databases constrain the draft state to assigned/annotating/in_review.
# After the draft is frozen, the latest signed snapshot determines its review stage.
_STAGE = """CASE WHEN a.state='in_review' THEN
    CASE (SELECT stage FROM collab_snapshots s WHERE s.assignment_id=a.assignment_id
          ORDER BY s.rowid DESC LIMIT 1)
    WHEN 'reviewer' THEN 'in_final' WHEN 'doctor' THEN 'finalized' ELSE 'in_review' END
    ELSE a.state END"""
_QUERY = f"""
SELECT a.assignment_id,a.project_id,a.case_id,a.student_id,a.reviewer_id,a.doctor_id,
       a.owner_id,a.lock_version,a.label_version_id,a.resume,{_STAGE} AS state,
       p.task_id,p.dataset_id,p.method_id AS project_method,v.method_id,v.revision,
       EXISTS(SELECT 1 FROM collab_snapshots s WHERE s.assignment_id=a.assignment_id
              AND s.stage='return') AS returned
FROM collab_assignments a JOIN collab_projects p USING(project_id)
LEFT JOIN imaging_versions v ON v.id=a.label_version_id
"""


def lookup(conn, aid):
    row = conn.execute(_QUERY + " WHERE a.assignment_id=?", (aid,)).fetchone()
    if not row:
        not_found()
    return dict(row)


def _visible(a, user):
    uid = user["user_id"]
    return ((uid == a["student_id"] and user["role"] == "student") or
            (uid == a["reviewer_id"] and user["role"] == "reviewer" and
             a["state"] in ("in_review", "in_final", "finalized")) or
            (uid == a["doctor_id"] and user["role"] == "doctor" and
             (a["state"] in ("in_final", "finalized") or (a["state"] == "in_review" and a["returned"]))))


def _actions(a, user):
    if user["user_id"] != a["owner_id"] or not _visible(a, user):
        return []
    return {("student", "annotating"): ["submit"], ("reviewer", "in_review"): ["send_doctor"],
            ("doctor", "in_final"): ["finalize", "return_reviewer"]}.get((user["role"], a["state"]), [])


def can_edit(a, user):
    return bool(_actions(a, user))


def _published(conn, a, user):
    # Readers see their last handoff, never another actor's work in progress.
    stage = None
    if user["role"] == "student" and a["state"] not in ("assigned", "annotating"):
        stage = "student"
    elif user["role"] == "reviewer" and a["state"] == "in_final":
        stage = "reviewer"
    elif user["role"] == "doctor" and a["state"] == "in_review":
        stage = "return"
    if stage:
        row = conn.execute(
            """SELECT revision FROM collab_snapshots WHERE assignment_id=? AND stage=?
               AND actor_id=? AND label_version_id=? ORDER BY rowid DESC LIMIT 1""",
            (a["assignment_id"], stage, user["user_id"], a["label_version_id"]),
        ).fetchone()
        if not row or row[0] > a["revision"]:
            not_found()
        return a | {"revision": row[0], "resume": None}
    return a


def visible_assignment(conn, aid, user):
    a = lookup(conn, aid)
    require_access(_visible(a, user))
    return _published(conn, a, user)


def _version(row):
    if row["label_version_id"] is None:
        return None
    return {"label_version_id": row["label_version_id"], "revision": row["revision"]}


def _with_version(row):
    item = dict(row)
    item["version"] = _version(row)
    del item["label_version_id"], item["revision"]
    return item


def view(conn, a, user):
    visible = _visible(a, user)
    require_access(visible or user["is_admin"])
    if visible:
        a = _published(conn, a, user)
    out = {k: a[k] for k in ("assignment_id", "project_id", "task_id", "case_id", "student_id",
                              "reviewer_id", "doctor_id", "owner_id", "state", "lock_version", "method_id")}
    if a["state"] == "finalized":
        out["owner_id"] = None
    out.update(version=None, can_edit=visible and can_edit(a, user), allowed_actions=_actions(a, user) if visible else [],
               notes=[], snapshots=[], write_regions=[], resume=None)
    if not visible:
        return out  # administrative progress only
    out.update(version=_version(a), resume=json.loads(a["resume"]) if a["resume"] else None)
    for row in conn.execute(
        """SELECT n.* FROM collab_notes n LEFT JOIN collab_return_notes r USING(note_id)
           WHERE n.assignment_id=? AND (n.kind!='return' OR r.return_snapshot_id IS NOT NULL OR
                 (n.author_id=? AND r.reviewer_snapshot_id=(
                     SELECT snapshot_id FROM collab_snapshots s WHERE s.assignment_id=n.assignment_id
                     ORDER BY s.rowid DESC LIMIT 1)))
           ORDER BY n.rowid""", (a["assignment_id"], user["user_id"]),
    ):
        if user["role"] == "student" and (row["author_id"] != user["user_id"] or row["kind"] != "question"):
            continue
        out["notes"].append(_with_version(row) | dict(location=json.loads(row["location"]),
                            published=False, resolved=False, confirmed_error=False, reply_to=None))
    for row in conn.execute(
        """SELECT snapshot_id,stage,actor_id,label_version_id,revision,created_at,parent_snapshot_id,active_seconds
           FROM collab_snapshots WHERE assignment_id=? ORDER BY rowid""", (a["assignment_id"],)
    ):
        if user["role"] == "student" and row["actor_id"] != user["user_id"]:
            continue
        out["snapshots"].append(_with_version(row) | {"valid": True})
    return out


def inbox(conn, user, mine, project_id, state):
    conditions, args = [], []
    if mine:
        conditions.append(f"a.owner_id=? AND ({_STAGE})!='finalized'")
        args.append(user["user_id"])
    if project_id is not None:
        conditions.append("a.project_id=?")
        args.append(project_id)
    if state is not None:
        conditions.append(f"({_STAGE})=?")
        args.append(state)
    if not user["is_admin"]:
        conditions.append("(a.student_id=? OR ((a.reviewer_id=? OR a.doctor_id=?) AND a.state='in_review'))")
        args.extend([user["user_id"]] * 3)
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    rows = conn.execute(_QUERY + where + " ORDER BY a.rowid DESC", args)
    return [view(conn, dict(a), user) for a in rows if _visible(a, user) or user["is_admin"]]


def frame(conn, settings, user, aid, plane, slice_index, label_value, label_version_id, view_revision, include_labels):
    a = visible_assignment(conn, aid, user)
    if (label_version_id is None) != (view_revision is None):
        fail(422, "INVALID_REQUEST", "读取历史切片时必须同时指定版本和修订号")
    if a["label_version_id"] is None:
        not_found()
    if label_version_id is not None and (label_version_id != a["label_version_id"] or view_revision > a["revision"]):
        not_found()
    revision = view_revision if view_revision is not None else a["revision"]
    return imaging.frame(conn, settings, a, plane, slice_index, label_value, revision, include_labels)


def snapshot(conn, aid, actor, stage, vid, rev, seconds=0):
    sid = uuid4().hex
    parent = conn.execute(
        "SELECT snapshot_id FROM collab_snapshots WHERE assignment_id=? ORDER BY rowid DESC LIMIT 1", (aid,),
    ).fetchone()
    conn.execute(
        """INSERT INTO collab_snapshots(snapshot_id,assignment_id,actor_id,stage,label_version_id,revision,
           created_at,parent_snapshot_id,active_seconds) VALUES(?,?,?,?,?,?,?,?,?)""",
        (sid, aid, actor, stage, vid, rev, db.now_iso(), parent[0] if parent else None, seconds),
    )
    return sid


def check_lock(a, body):
    if body["expected_lock_version"] != a["lock_version"]:
        fail(409, "STALE_ASSIGNMENT", "工作单已更新", current_lock_version=a["lock_version"])


def _resume(location):
    return json.dumps({k: location[k] for k in ("plane", "slice_index", "label_value")})


def _guard(conn, a, user, body):
    """Verify both optimistic locks and the signed handoff opening this round."""
    if a["state"] == "assigned" and user["user_id"] == a["owner_id"] == a["student_id"]:
        check_lock(a, body)
        fail(409, "INVALID_STATE", "请先起稿")
    require_access(can_edit(a, user))
    check_lock(a, body)
    if body["label_version_id"] != a["label_version_id"] or body["expected_revision"] != a["revision"]:
        fail(409, "STALE_REVISION", "请重新读取掩码", current_revision=a["revision"])
    signed = conn.execute(
        """SELECT snapshot_id,stage,actor_id,label_version_id,revision FROM collab_snapshots
           WHERE assignment_id=? ORDER BY rowid DESC LIMIT 1""", (a["assignment_id"],),
    ).fetchone()
    expected = {
        "annotating": {"initial": a["student_id"]},
        "in_review": {"student": a["student_id"], "return": a["doctor_id"]},
        "in_final": {"reviewer": a["reviewer_id"]},
    }[a["state"]]
    if (not signed or expected.get(signed["stage"]) != signed["actor_id"]
            or signed["label_version_id"] != a["label_version_id"] or signed["revision"] > a["revision"]):
        fail(409, "INVALID_STATE", "当前阶段缺少匹配的交接快照")
    return signed


def prepare_edit(conn, a, user, body):
    """Call inside ws.write before drawing, restoring or accepting an Agent preview."""
    signed = _guard(conn, a, user, body)
    if "revision" in body and not signed["revision"] <= body["revision"] < a["revision"]:
        fail(422, "INVALID_REQUEST", "只能恢复本轮接手版本或本轮保存的历史修订")
    # Only thaw the working head. A failed edit rolls this back with its receipt.
    if a["state"] != "annotating":
        conn.execute("UPDATE imaging_versions SET completed=0 WHERE id=? AND revision=?",
                     (a["label_version_id"], a["revision"]))


def _add_note(conn, settings, a, user, signed, kind, text, loc):
    require_access((user["role"], kind) in (("student", "question"), ("doctor", "return")))
    if not text.strip():
        fail(422, "INVALID_REQUEST", "请填写批注意见")
    imaging.validate_region(conn, settings, a, loc)
    nid = uuid4().hex
    conn.execute(
        """INSERT INTO collab_notes(note_id,assignment_id,author_id,kind,body,location,label_version_id,
           revision,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
        (nid, a["assignment_id"], user["user_id"], kind, text.strip(), json.dumps(loc),
         a["label_version_id"], a["revision"], db.now_iso()),
    )
    if kind == "return":
        conn.execute("INSERT INTO collab_return_notes(note_id,reviewer_snapshot_id) VALUES(?,?)",
                     (nid, signed["snapshot_id"]))
    return nid


def _whole_slice(conn, settings, a):
    task, case = imaging._context(conn, a, settings)
    if a["resume"]:
        loc = json.loads(a["resume"])
    else:
        plane = task["plane"]
        loc = dict(plane=plane, slice_index=n_slices(case.image.shape, plane) // 2,
                   label_value=next(int(k) for k in task["labels"] if int(k) > 0))
    height, width = case.slice_hw(loc["plane"])
    return loc | {"box": [0, 0, width, height]}


def _return_notes(conn, settings, a, user, signed, body):
    reason = body.get("reason", "").strip()
    if not reason:
        fail(422, "INVALID_REQUEST", "请填写退回给研究生的修改意见")
    ids = list(body.get("note_ids", []))
    loc = body.get("location")
    if ids and (loc or len(set(ids)) != len(ids)):
        fail(422, "INVALID_REQUEST", "请指定一个新定位或一组不重复的退回批注")
    # Older clients save anchored draft notes first. Only this round's own
    # drafts are eligible, even when the last return used the same revision.
    attached = []
    for nid in ids:
        note = conn.execute(
            """SELECT n.body,n.location,n.revision FROM collab_notes n JOIN collab_return_notes r USING(note_id)
               WHERE n.note_id=? AND n.assignment_id=? AND n.author_id=? AND n.kind='return'
               AND n.label_version_id=? AND r.reviewer_snapshot_id=? AND r.return_snapshot_id IS NULL""",
            (nid, a["assignment_id"], user["user_id"], a["label_version_id"], signed["snapshot_id"]),
        ).fetchone()
        if not note:
            fail(422, "INVALID_REQUEST", "退回批注必须属于本工作单当前终审轮次")
        attached.append(note)
    if attached:
        loc = json.loads(attached[0]["location"])
    elif not loc:
        loc = _whole_slice(conn, settings, a)
    if not any(n["body"] == reason and n["revision"] == a["revision"] for n in attached):
        ids.append(_add_note(conn, settings, a, user, signed, "return", reason, loc))
    return ids, _resume(loc)


def _transition(conn, settings, a, user, signed, body):
    action, aid = body["action"], a["assignment_id"]
    require_access(action in _actions(a, user))
    stage, next_owner = {
        "submit": ("student", a["reviewer_id"]),
        "send_doctor": ("reviewer", a["doctor_id"]),
        "return_reviewer": ("return", a["reviewer_id"]),
        # The old DB requires a non-null owner. The public finalized view has none.
        "finalize": ("doctor", a["doctor_id"]),
    }[action]
    ids, resume = [], a["resume"]
    if action == "return_reviewer":
        ids, resume = _return_notes(conn, settings, a, user, signed, body)
    elif {"reason", "note_ids", "location"} & body.keys():
        fail(422, "INVALID_REQUEST", "签署当前版本时不接受额外批注")
    vid, rev = a["label_version_id"], a["revision"]
    frozen = conn.execute(
        "UPDATE imaging_versions SET completed=1 WHERE id=? AND revision=? AND (completed=0 OR ?)",
        (vid, rev, action != "submit"),
    )
    if not frozen.rowcount:
        fail(409, "INVALID_STATE", "当前工作稿无法签署")
    sid = snapshot(conn, aid, user["user_id"], stage, vid, rev, body.get("active_seconds", 0))
    conn.executemany("UPDATE collab_return_notes SET return_snapshot_id=? WHERE note_id=?",
                     ((sid, nid) for nid in ids))
    conn.execute(
        """UPDATE collab_assignments SET state='in_review',owner_id=?,resume=?,lock_version=lock_version+1
           WHERE assignment_id=?""", (next_owner, resume, aid),
    )


def write(conn, settings, user, aid, operation, body):
    with ws.write(conn):
        # A handoff can replay after the actor has lost write access.
        a = visible_assignment(conn, aid, user)
        key = (user, operation, aid, body)
        if old := receipts.replay(conn, *key):
            return old
        if operation in ("edit", "restore"):
            prepare_edit(conn, a, user, body)
            if operation == "restore":
                _, v = imaging._view(conn, settings, a, body["plane"], body["slice_index"], body["label_value"])
                ws.writable(v, body["expected_revision"])
                ws.append_restore(conn, v, body["revision"])
            else:
                imaging.edit(conn, settings, a, body)
            conn.execute("UPDATE collab_assignments SET resume=? WHERE assignment_id=?", (_resume(body), aid))
        elif operation == "note":
            signed = _guard(conn, a, user, body)
            if "reply_to" in body:
                fail(422, "INVALID_REQUEST", "当前只支持带定位的独立批注")
            _add_note(conn, settings, a, user, signed, body["kind"], body["body"], body["location"])
            conn.execute("UPDATE collab_assignments SET resume=?,lock_version=lock_version+1 WHERE assignment_id=?",
                         (_resume(body["location"]), aid))
        elif operation == "transition":
            signed = _guard(conn, a, user, body)
            _transition(conn, settings, a, user, signed, body)
        else:
            raise ValueError("unknown operation")
        return receipts.save(conn, *key, view(conn, lookup(conn, aid), user))
