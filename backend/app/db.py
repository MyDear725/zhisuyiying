"""SQLite 访问（标准库 sqlite3，WAL 模式）。"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.executescript(SCHEMA_PATH.with_name("imaging_schema.sql").read_text(encoding="utf-8"))
    for filename in ("auth.sql", "schema.sql"):
        conn.executescript((SCHEMA_PATH.parent / "collab" / filename).read_text(encoding="utf-8"))
    migrate(conn)
    conn.commit()


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def migrate(conn: sqlite3.Connection) -> None:
    """幂等迁移：为旧版数据库补充多数据集字段（已有记录归入默认数据集）。"""
    private_columns = _columns(conn, "imaging_private_datasets")
    if private_columns and "region" not in private_columns:
        conn.execute("ALTER TABLE imaging_private_datasets ADD COLUMN region TEXT")
    for table in ("cases", "import_runs"):
        if "dataset_id" not in _columns(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN dataset_id TEXT NOT NULL DEFAULT 'msd_task04_hippocampus'")
    if "dataset_row" not in _columns(conn, "retrieval_index"):
        conn.execute("ALTER TABLE retrieval_index ADD COLUMN dataset_row INTEGER")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cases_dataset ON cases(dataset_id, split)")


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def row_dict(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row is not None else None
