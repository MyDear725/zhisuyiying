"""Account provisioning and session persistence against a test-only database."""
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest

from app import db
from app.collab import auth
from app.collab.errors import CollabError


@pytest.fixture
def accounts(tmp_path):
    path = tmp_path / "auth.db"
    with closing(db.connect(path)) as conn:
        conn.executescript(Path(auth.__file__).with_suffix(".sql").read_text(encoding="utf-8"))
        with db.transaction(conn):
            auth.create_user(conn, "u1", "first", "临时口令", "甲", "student", True)
    return path


def test_account_fields_and_caller_transaction(accounts):
    with closing(db.connect(accounts)) as conn:
        auth.create_user(conn, "u2", "second", "临时口令", "乙", "doctor")
        rows = conn.execute("SELECT password_salt, password_hash FROM collab_users").fetchall()
        assert rows[0]["password_salt"] != rows[1]["password_salt"]
        assert rows[0]["password_hash"] != rows[1]["password_hash"]
        assert all(len(r["password_hash"]) == 32 for r in rows)
        conn.rollback()
        assert auth.users(conn) == [{"user_id": "u1", "display_name": "甲", "role": "student", "is_admin": True}]
        for username, password in (("first", "wrong"), ("missing", "临时口令")):
            with pytest.raises(CollabError) as error:
                auth.login(conn, username, password)
            assert (error.value.status, error.value.code) == (401, "UNAUTHENTICATED")
        assert conn.execute("SELECT COUNT(*) FROM collab_sessions").fetchone()[0] == 0


def test_session_isolation_expiry_and_restart(accounts):
    with closing(db.connect(accounts)) as conn:
        first = auth.login(conn, "first", "临时口令")
        second = auth.login(conn, "first", "临时口令")
        assert first["access_token"] != second["access_token"]
        assert first["user"] == auth.users(conn)[0]
        assert datetime.fromisoformat(first["expires_at"]).utcoffset() is not None
        assert all(len(row[0]) == 32 for row in conn.execute("SELECT token_hash FROM collab_sessions"))
        header = "Bearer " + first["access_token"]
        other = "Bearer " + second["access_token"]
        assert auth.logout(conn, header) == {"ok": True}

    with closing(db.connect(accounts)) as conn:
        for invalid in (None, "Bearer ", "Basic token", second["access_token"], header):
            with pytest.raises(CollabError) as error:
                auth.current_user(conn, invalid)
            assert error.value.status == 401
        assert auth.current_user(conn, other) == second["user"]
        conn.execute("UPDATE collab_users SET is_admin=0")
        assert auth.current_user(conn, other)["is_admin"] is False
        conn.execute("UPDATE collab_sessions SET expires_at=0")
        with pytest.raises(CollabError) as expired:
            auth.current_user(conn, other)
        assert expired.value.status == 401
