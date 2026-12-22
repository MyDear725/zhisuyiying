"""Idempotent writes under the same transaction as the operation."""
import json

from .. import db, imaging_workspace as ws
from .errors import fail


def replay(conn, user, operation, target, body):
    row = conn.execute(
        "SELECT signature,result FROM collab_receipts WHERE user_id=? AND request_id=?",
        (user["user_id"], body["request_id"]),
    ).fetchone()
    if row is None:
        return None
    if row["signature"] != ws.signature([operation, target, body]):
        fail(409, "IDEMPOTENCY_MISMATCH", "同一请求号已用于其他内容")
    return json.loads(row["result"])


def save(conn, user, operation, target, body, result):
    conn.execute(
        "INSERT INTO collab_receipts(user_id,request_id,signature,result,created_at) VALUES(?,?,?,?,?)",
        (user["user_id"], body["request_id"], ws.signature([operation, target, body]),
         json.dumps(result, ensure_ascii=False), db.now_iso()),
    )
    return result
