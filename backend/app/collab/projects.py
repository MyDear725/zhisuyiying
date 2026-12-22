"""Administrative project membership, dataset visibility and manual dispatch."""
from uuid import uuid4

from .. import db, imaging_workspace as ws
from . import assignments, imaging, receipts
from .errors import fail, not_found, require_access


def _project(conn, pid):
    row = conn.execute(
        "SELECT project_id,name,dataset_id,task_id,method_id FROM collab_projects WHERE project_id=?", (pid,)
    ).fetchone()
    if not row:
        not_found()
    members = conn.execute("SELECT user_id FROM collab_members WHERE project_id=? ORDER BY rowid", (pid,))
    return dict(row) | dict(member_ids=[m[0] for m in members], settings_revision=0, learning_enabled=False,
                            external_allowed=vision_allowed(conn, pid), protocol_version=None)


def vision_allowed(conn, pid):
    return conn.execute("SELECT 1 FROM collab_vision_projects WHERE project_id=?", (pid,)).fetchone() is not None


def projects(conn, user):
    ids = conn.execute(
        """SELECT project_id FROM collab_projects WHERE ? OR project_id IN
           (SELECT project_id FROM collab_members WHERE user_id=?) ORDER BY rowid DESC""",
        (user["is_admin"], user["user_id"]),
    )
    return [_project(conn, p[0]) for p in ids]


def datasets(conn, settings, user):
    allowed = None
    if not user["is_admin"]:
        allowed = {(p["dataset_id"], p["task_id"]) for p in projects(conn, user)}
    return imaging.datasets(conn, settings, allowed=allowed)


def create(conn, settings, user, body):
    require_access(user["is_admin"])
    key = (user, "createProject", None, body)
    if old := receipts.replay(conn, *key):
        return old
    ds, task = body["dataset_id"], body["task_id"]
    # Availability checks may load model metadata. Never block other writers on that work.
    choices = imaging.datasets(conn, settings, allowed={(ds, task)})
    methods = {m["method_id"] for d in choices for m in d["methods"]}
    if not body["name"].strip() or body["method_id"] not in methods:
        fail(422, "INVALID_REQUEST", "请检查项目名称、数据集、任务和起稿方式")
    with ws.write(conn):
        if old := receipts.replay(conn, *key):
            return old
        members = body["member_ids"]
        known = {u[0] for u in conn.execute("SELECT user_id FROM collab_users")}
        if len(set(members)) != len(members) or not set(members) <= known:
            fail(422, "INVALID_REQUEST", "成员重复或不存在")
        pid = uuid4().hex
        conn.execute(
            """INSERT INTO collab_projects(project_id,name,dataset_id,task_id,method_id,created_by,created_at)
               VALUES(?,?,?,?,?,?,?)""",
            (pid, body["name"], ds, task, body["method_id"], user["user_id"], db.now_iso()),
        )
        conn.executemany("INSERT INTO collab_members(project_id,user_id) VALUES(?,?)", ((pid, m) for m in members))
        return receipts.save(conn, *key, _project(conn, pid))


def cases(conn, settings, user, pid, assigned):
    require_access(user["is_admin"])
    p = _project(conn, pid)
    taken = {r[0] for r in conn.execute("SELECT case_id FROM collab_assignments WHERE project_id=?", (pid,))}
    rows = imaging.samples(conn, p["dataset_id"], p["task_id"], settings)
    return [s | {"assigned": s["case_id"] in taken} for s in rows
            if assigned is None or (s["case_id"] in taken) == assigned]


def assign(conn, user, pid, body):
    require_access(user["is_admin"])
    with ws.write(conn):
        p = _project(conn, pid)
        key = (user, "assign", pid, body)
        if old := receipts.replay(conn, *key):
            return old
        roles = dict(conn.execute(
            "SELECT u.user_id,u.role FROM collab_users u JOIN collab_members m USING(user_id) WHERE m.project_id=?",
            (pid,),
        ))
        if any(roles.get(body[role + "_id"]) != role for role in ("student", "reviewer", "doctor")):
            fail(422, "INVALID_REQUEST", "需从项目成员中分别指定学生、研究生和医生")
        case = body["case_id"]
        imaging.validate_case(conn, p["dataset_id"], p["task_id"], case)
        aid = uuid4().hex
        added = conn.execute(
            """INSERT INTO collab_assignments(assignment_id,project_id,case_id,student_id,reviewer_id,
               doctor_id,owner_id,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(project_id,case_id) DO NOTHING""",
            (aid, pid, case, body["student_id"], body["reviewer_id"], body["doctor_id"],
             body["student_id"], user["user_id"], db.now_iso()),
        )
        if not added.rowcount:
            fail(409, "CASE_ASSIGNED", "该病例在本项目已派单")
        a = assignments.lookup(conn, aid)
        return receipts.save(conn, *key, assignments.view(conn, a, user))
