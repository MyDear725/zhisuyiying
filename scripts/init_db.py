"""仅创建（或补齐）数据库表结构，不导入数据。通常无需单独运行：init_data.py 会自动调用。"""
import _bootstrap  # noqa: F401
from app import db as dbm
from app.config import get_settings

if __name__ == "__main__":
    s = get_settings()
    conn = dbm.connect(s.db_path)
    dbm.init_schema(conn)
    print("数据库已就绪：", s.db_path)
