"""清空本机学习记录（作答、草稿、提示、评分、收藏/错题），保留题库、标签与教师设置。

用法：python scripts/reset_learning_records.py [--yes]
"""
import argparse

import _bootstrap  # noqa: F401
from app import db as dbm
from app.config import get_settings

TABLES = ("hint_usages", "scores", "attempt_masks", "attempts", "bookmarks")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--yes", action="store_true", help="不再确认")
    args = ap.parse_args()
    s = get_settings()
    if not args.yes and input(f"将清空 {s.db_path} 中的全部学习记录，输入 yes 确认：").strip() != "yes":
        raise SystemExit("已取消")
    conn = dbm.connect(s.db_path)
    with dbm.transaction(conn):
        for t in TABLES:
            conn.execute(f"DELETE FROM {t}")
    print("已清空学习记录：", ", ".join(TABLES))
