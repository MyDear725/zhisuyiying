"""Server-side collaboration accounts and expiring bearer sessions."""
from __future__ import annotations

import hashlib
import secrets
import time
from datetime import datetime, timezone

from .. import db
from .errors import fail

_ITERATIONS = 600_000
_SESSION_SECONDS = 8 * 60 * 60


def _derive(password, salt, iterations):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


def create_user(conn, user_id, username, password, display_name, role, is_admin=False):
    """Provision an account locally. The caller controls the transaction."""
    if not all(isinstance(s, str) and s.strip() for s in (user_id, username, password, display_name)):
        raise ValueError("用户编号、登录名、密码及显示名不能为空")
    if role not in ("student", "reviewer", "doctor") or not isinstance(is_admin, bool):
        raise ValueError("用户角色或管理权限无效")
    salt = secrets.token_bytes(16)
    conn.execute(
        """INSERT INTO collab_users
           (user_id,username,display_name,role,is_admin,password_salt,password_hash,password_iterations)
           VALUES(?,?,?,?,?,?,?,?)""",
        (user_id, username, display_name, role, is_admin, salt, _derive(password, salt, _ITERATIONS), _ITERATIONS),
    )


def _public(row):
    return {
        "user_id": row["user_id"], "display_name": row["display_name"],
        "role": row["role"], "is_admin": bool(row["is_admin"]),
    }


def users(conn):
    rows = conn.execute("SELECT user_id,display_name,role,is_admin FROM collab_users ORDER BY user_id")
    return [_public(row) for row in rows]


def _digest(token):
    return hashlib.sha256(token.encode("ascii")).digest()


def _bearer_hash(authorization):
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token or not token.isascii():
        fail(401, "UNAUTHENTICATED", "请重新登录")
    return _digest(token)


def login(conn, username, password):
    account = conn.execute("SELECT * FROM collab_users WHERE username=?", (username,)).fetchone()
    # Do the same work for unknown names. Avoid holding SQLite's write lock during the KDF.
    salt = account["password_salt"] if account else bytes(16)
    iterations = account["password_iterations"] if account else _ITERATIONS
    candidate = _derive(password, salt, iterations)
    if not account or not secrets.compare_digest(account["password_hash"], candidate):
        fail(401, "UNAUTHENTICATED", "用户名或密码错误")

    token = secrets.token_urlsafe(32)
    now = int(time.time())
    expires = now + _SESSION_SECONDS
    with db.transaction(conn):
        conn.execute("DELETE FROM collab_sessions WHERE expires_at<=?", (now,))
        conn.execute(
            "INSERT INTO collab_sessions(token_hash,user_id,expires_at) VALUES(?,?,?)",
            (_digest(token), account["user_id"], expires),
        )
    return {
        "access_token": token, "user": _public(account),
        "expires_at": datetime.fromtimestamp(expires, timezone.utc).isoformat(),
    }


def current_user(conn, authorization):
    # Role and administrator status are evaluated from the current account on each request.
    row = conn.execute(
        """SELECT u.user_id,u.display_name,u.role,u.is_admin
           FROM collab_sessions s JOIN collab_users u ON u.user_id=s.user_id
           WHERE s.token_hash=? AND s.expires_at>?""",
        (_bearer_hash(authorization), int(time.time())),
    ).fetchone()
    if row is None:
        fail(401, "UNAUTHENTICATED", "请重新登录")
    return _public(row)


def logout(conn, authorization):
    digest = _bearer_hash(authorization)
    with db.transaction(conn):
        result = conn.execute(
            "DELETE FROM collab_sessions WHERE token_hash=? AND expires_at>?", (digest, int(time.time()))
        )
        if not result.rowcount:
            fail(401, "UNAUTHENTICATED", "请重新登录")
    return {"ok": True}
