"""Round 1 visibility, exact revisions, anchored questions and atomic handoff."""
import json
from uuid import uuid4

from .. import db, imaging_workspace as ws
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
       p.task_id,p.dataset_id,p.method_id AS project_method,v.method_id,v.revision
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
            (uid == a["doctor_id"] and user["role"] == "doctor" and a["state"] in ("in_final", "finalized")))


def _actions(a, user):
    if user["user_id"] != a["owner_id"]:
        return []
    action = {("student", "annotating"): "submit", ("reviewer", "in_review"): "send_doctor",
              ("doctor", "in_final"): "finalize"}.get((user["role"], a["state"]))
    return [action] if action else []


def can_edit(a, user):
    return bool(set(_actions(a, user)) & {"submit", "send_doctor"})


def _published(conn, a, user):
    # The student may read the signed submission, never an unfinished reviewer draft.
    if user["role"] == "student" and a["state"] == "in_review":
        row = conn.execute("SELECT revision FROM collab_snapshots WHERE assignment_id=? AND stage='student' "
                           "ORDER BY rowid DESC LIMIT 1", (a["assignment_id"],)).fetchone()
        if row:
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
    out.update(version=None, can_edit=visible and can_edit(a, user), allowed_actions=_actions(a, user) if visible else [],
               notes=[], snapshots=[], write_regions=[], resume=None)
    if not visible:
        return out  # administrative progress only
    out.update(version=_version(a), resume=json.loads(a["resume"]) if a["resume"] else None)
    for row in conn.execute("SELECT * FROM collab_notes WHERE assignment_id=? ORDER BY rowid",
                            (a["assignment_id"],)):
        out["notes"].append(_with_version(row) | dict(location=json.loads(row["location"]),
                            published=False, resolved=False, confirmed_error=False, reply_to=None))
    for row in conn.execute(
        """SELECT snapshot_id,stage,actor_id,label_version_id,revision,created_at,parent_snapshot_id,active_seconds
           FROM collab_snapshots WHERE assignment_id=? ORDER BY rowid""", (a["assignment_id"],)
    ):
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
    parent = conn.execute(
        "SELECT snapshot_id FROM collab_snapshots WHERE assignment_id=? ORDER BY rowid DESC LIMIT 1", (aid,),
    ).fetchone()
    conn.execute(
        """INSERT INTO collab_snapshots(snapshot_id,assignment_id,actor_id,stage,label_version_id,revision,
           created_at,parent_snapshot_id,active_seconds) VALUES(?,?,?,?,?,?,?,?,?)""",
        (uuid4().hex, aid, actor, stage, vid, rev, db.now_iso(), parent[0] if parent else None, seconds),
    )


def check_lock(a, body):
    if body["expected_lock_version"] != a["lock_version"]:
        fail(409, "STALE_ASSIGNMENT", "工作单已更新", current_lock_version=a["lock_version"])


def _resume(location):
    return json.dumps({k: location[k] for k in ("plane", "slice_index", "label_value")})


def _question(conn, settings, a, body):
    require_access(body["kind"] == "question")
    if not body["body"].strip() or "reply_to" in body:
        fail(422, "INVALID_REQUEST", "首次提交仅支持带定位的独立疑问")
    loc = body["location"]
    imaging.validate_region(conn, settings, a, loc)
    conn.execute(
        """INSERT INTO collab_notes(note_id,assignment_id,author_id,kind,body,location,label_version_id,
           revision,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
        (uuid4().hex, a["assignment_id"], a["student_id"], body["kind"], body["body"],
         json.dumps(loc), a["label_version_id"], a["revision"], db.now_iso()),
    )
    conn.execute("UPDATE collab_assignments SET resume=?,lock_version=lock_version+1 WHERE assignment_id=?",
                 (_resume(loc), a["assignment_id"]))


def _submit(conn, a, body):
    require_access(body["action"] == "submit")
    if "note_ids" in body:
        fail(422, "INVALID_REQUEST", "首次提交无需指定退回批注")
    vid, rev, aid = a["label_version_id"], a["revision"], a["assignment_id"]
    changed = conn.execute("UPDATE imaging_versions SET completed=1 WHERE id=? AND revision=? AND completed=0",
                           (vid, rev))
    if not changed.rowcount:
        fail(409, "INVALID_STATE", "当前工作稿已冻结")
    snapshot(conn, aid, a["student_id"], "student", vid, rev, body.get("active_seconds", 0))
    conn.execute(
        """UPDATE collab_assignments SET state='in_review',owner_id=reviewer_id,lock_version=lock_version+1
           WHERE assignment_id=?""", (aid,),
    )


def write(conn, settings, user, aid, operation, body):
    with ws.write(conn):
        # Replays remain visible to the submitter after ownership passes to the reviewer.
        a = visible_assignment(conn, aid, user)
        key = (user, operation, aid, body)
        if old := receipts.replay(conn, *key):
            return old
        review = operation == "transition" and body["action"] in ("send_doctor", "finalize")
        refining = operation in ("edit", "restore") and user["role"] == "reviewer"
        if review:
            require_access(body["action"] in _actions(a, user))
        elif refining:
            require_access(can_edit(a, user))
        else:
            require_access(user["user_id"] == a["owner_id"] == a["student_id"])
        check_lock(a, body)
        if not review and not refining and a["state"] != "annotating":
            fail(409, "INVALID_STATE", "请先起稿")
        if body["label_version_id"] != a["label_version_id"] or body["expected_revision"] != a["revision"]:
            fail(409, "STALE_REVISION", "请重新读取掩码", current_revision=a["revision"])
        if review:
            if "note_ids" in body or "reason" in body:
                fail(422, "INVALID_REQUEST", "签署当前版本时不接受额外批注")
            if body["action"] == "send_doctor":
                conn.execute("UPDATE imaging_versions SET completed=1 WHERE id=? AND revision=?",
                             (a["label_version_id"], a["revision"]))
            elif not ws.version(conn, a["label_version_id"])["completed"]:
                fail(409, "INVALID_STATE", "只能审核已提交的版本")
            snapshot(conn, aid, user["user_id"], user["role"], a["label_version_id"],
                     a["revision"], body.get("active_seconds", 0))
            conn.execute("""UPDATE collab_assignments SET owner_id=doctor_id,lock_version=lock_version+1
                            WHERE assignment_id=?""", (aid,))
        elif operation in ("edit", "restore"):
            if refining:
                # Append to the history in this transaction. The signed student revision
                # and its content are immutable, including when validation fails.
                signed = conn.execute("SELECT revision FROM collab_snapshots WHERE assignment_id=? "
                                      "AND label_version_id=? AND stage='student' ORDER BY rowid DESC LIMIT 1",
                                      (aid, a["label_version_id"])).fetchone()
                if not signed or signed[0] > a["revision"]:
                    fail(409, "INVALID_STATE", "未找到匹配的学生提交稿")
                conn.execute("UPDATE imaging_versions SET completed=0 WHERE id=? AND revision=?",
                             (a["label_version_id"], a["revision"]))
            if operation == "restore":
                if not 0 <= body["revision"] < a["revision"]:
                    fail(422, "INVALID_REQUEST", "请指定当前版本的历史修订")
                _, v = imaging._view(conn, settings, a, body["plane"], body["slice_index"], body["label_value"])
                ws.writable(v, body["expected_revision"])
                ws.append_restore(conn, v, body["revision"])
            else:
                imaging.edit(conn, settings, a, body)
            conn.execute("UPDATE collab_assignments SET resume=? WHERE assignment_id=?", (_resume(body), aid))
        elif operation == "note":
            _question(conn, settings, a, body)
        elif operation == "transition":
            _submit(conn, a, body)
        else:
            raise ValueError("unknown operation")
        return receipts.save(conn, *key, view(conn, lookup(conn, aid), user))
