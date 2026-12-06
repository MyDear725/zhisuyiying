"""测试夹具。

* 纯算法测试（评分、方向、掩膜编解码、安全解压）不依赖真实数据。
* 数据与接口测试使用 scripts/init_data.py 生成的真实派生数据（data/derived），
  但每个测试使用数据库的临时副本，不会改动真实学习记录。
  若尚未初始化数据，这些测试会被跳过并给出提示。
"""
import os
import sqlite3
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
PROJECT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

DATA_DIR = Path(os.environ.get("ZSYY_DATA_DIR", PROJECT / "data"))
REAL_DB = DATA_DIR / "app.db"
DATA_READY = (DATA_DIR / "derived" / "init_report.json").is_file() and REAL_DB.is_file()

requires_data = pytest.mark.skipif(not DATA_READY, reason="真实数据未初始化：请先运行 python scripts/init_data.py")

TEACHER = {"X-Demo-Role": "teacher"}


@pytest.fixture()
def tmp_db(tmp_path, monkeypatch):
    if not DATA_READY:
        pytest.skip("真实数据未初始化：请先运行 python scripts/init_data.py")
    dst = tmp_path / "app.db"
    src = sqlite3.connect(str(REAL_DB))
    out = sqlite3.connect(str(dst))
    src.backup(out)
    src.close()
    # 测试从"干净"的学习记录开始（只改临时副本）
    out.execute("PRAGMA foreign_keys = OFF")
    for t in ("annotation_revisions", "annotation_resume", "annotation_requests", "annotation_coverage", "model_inferences", "model_volumes", "multiclass_edits"):
        if out.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone():
            out.execute(f"DELETE FROM {t}")
    if out.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='annotation_runs'").fetchone():
        out.execute("DELETE FROM annotation_runs")
    for t in ("hint_usages", "scores", "attempt_masks", "attempts", "bookmarks", "label_reviews", "label_slices"):
        out.execute(f"DELETE FROM {t}")
    out.execute("UPDATE exercises SET status='published', answer_label_version_id = (SELECT id FROM label_versions lv"
                " WHERE lv.case_id = exercises.case_id AND lv.plane = exercises.plane AND lv.source='dataset_gt')")
    out.execute("DELETE FROM label_versions WHERE source != 'dataset_gt'")
    out.commit()
    out.close()
    monkeypatch.setenv("ZSYY_DATA_DIR", str(DATA_DIR))
    monkeypatch.setenv("ZSYY_DB_PATH", str(dst))
    monkeypatch.setenv("ZSYY_FRONTEND_DIST", str(tmp_path / "no_dist"))
    return dst


def make_client(max_body: int | None = None):
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from app.config import get_settings
    from app.main import create_app
    s = get_settings()
    if max_body is not None:
        s = replace(s, max_body_bytes=max_body)
    return TestClient(create_app(s))


@pytest.fixture()
def client(tmp_db):
    with make_client() as c:
        yield c
