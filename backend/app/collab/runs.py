"""Draft generation. Compute outside write transactions, install one version atomically."""
import logging
import time
from contextlib import closing
from uuid import uuid4

from .. import db, imaging_workspace as ws
from . import assignments, imaging, receipts
from .errors import fail, not_found, require_access

log = logging.getLogger(__name__)


def _run(conn, aid, rid):
    row = conn.execute(
        "SELECT run_id,assignment_id,status,reason,label_version_id FROM collab_runs WHERE assignment_id=? AND run_id=?",
        (aid, rid),
    ).fetchone()
    if not row:
        not_found()
    result = dict(row)
    vid = result.pop("label_version_id")
    result["version"] = None if vid is None else dict(label_version_id=vid, revision=0)
    return result


def status(conn, user, aid, rid):
    assignments.visible_assignment(conn, aid, user)
    return _run(conn, aid, rid)


def _install(conn, settings, a, rid, method_id, prepared=None):
    vid = imaging.create_version(conn, settings, a, rid, method_id, prepared)
    aid = a["assignment_id"]
    assignments.snapshot(conn, aid, a["student_id"], "initial", vid, 0)
    conn.execute(
        """UPDATE collab_assignments SET state='annotating',label_version_id=?,lock_version=lock_version+1
           WHERE assignment_id=?""", (vid, aid),
    )
    conn.execute("UPDATE collab_runs SET status='ready',label_version_id=? WHERE run_id=?", (vid, rid))


def recover_interrupted(conn):
    # v1 uses one local Uvicorn worker with in-process BackgroundTasks.
    with ws.write(conn):
        conn.execute(
            """UPDATE collab_runs SET status='failed', reason='服务已重启，请重新起稿或选择手绘'
               WHERE status IN ('queued','running')"""
        )


def _execute(settings, rid, a, method):
    with closing(db.connect(settings.db_path)) as conn:
        with ws.write(conn):
            if not conn.execute("UPDATE collab_runs SET status='running' WHERE run_id=? AND status='queued'",
                                (rid,)).rowcount:
                return
        try:
            result = imaging.auto_infer(conn, settings, a, method)
            with ws.write(conn):
                current = assignments.lookup(conn, a["assignment_id"])
                if not conn.execute("SELECT 1 FROM collab_runs WHERE run_id=? AND status='running'", (rid,)).fetchone():
                    return
                if (current["state"] != "assigned" or current["owner_id"] != a["owner_id"]
                        or current["lock_version"] != a["lock_version"]
                        or current["project_method"] != method["method_id"]):
                    fail(409, "INVALID_STATE", "起稿期间工作单已变化")
                _install(conn, settings, current, rid, method["method_id"], result)
        except Exception as exc:
            log.warning("Collaboration run %s failed (%s)", rid, type(exc).__name__)
            with ws.write(conn):
                conn.execute(
                    """UPDATE collab_runs SET status='failed',reason='自动起稿失败，请检查模型与数据或改用手绘'
                       WHERE run_id=? AND status='running'""", (rid,),
                )


def _authorize_start(a, user, body):
    require_access(user["user_id"] == a["owner_id"] == a["student_id"])
    assignments.check_lock(a, body)
    if a["state"] != "assigned":
        fail(409, "INVALID_STATE", "已有初稿，请继续标注")
    if body["method_id"] not in (imaging.MANUAL, a["project_method"]):
        fail(422, "INVALID_REQUEST", "请使用项目指定的方法或手绘")


def start(conn, settings, user, aid, body, background=None):
    key = (user, "start", aid, body)
    a = assignments.visible_assignment(conn, aid, user)
    if old := receipts.replay(conn, *key):
        return old
    _authorize_start(a, user, body)
    mid = body["method_id"]
    method = imaging.prepare_method(conn, settings, a, mid)
    with ws.write(conn):
        a = assignments.visible_assignment(conn, aid, user)
        if old := receipts.replay(conn, *key):
            return old
        _authorize_start(a, user, body)
        if conn.execute(
            "SELECT 1 FROM collab_runs WHERE assignment_id=? AND status IN ('queued','running')", (aid,)
        ).fetchone():
            fail(409, "INVALID_STATE", "已在起稿，请等待当前任务完成")
        rid = uuid4().hex
        conn.execute(
            """INSERT INTO collab_runs(run_id,assignment_id,user_id,method_id,status,started)
               VALUES(?,?,?,?,'queued',?)""", (rid, aid, user["user_id"], mid, time.time()),
        )
        if mid == imaging.MANUAL:
            _install(conn, settings, a, rid, mid)
        else:
            background.add_task(_execute, settings, rid, a, method)
        return receipts.save(conn, *key, _run(conn, aid, rid))
