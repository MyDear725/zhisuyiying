"""An isolated FastAPI process for the browser test, with no mock endpoints or patient data."""
import os
from pathlib import Path
import sys

import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "backend"), str(ROOT / "backend/tests")]

if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve() / "data"
    os.environ.update(ZSYY_DATA_DIR=str(folder), ZSYY_DB_PATH=str(folder / "app.db"),
                      ZSYY_FRONTEND_DIST=str(folder / "no-dist"), ZSYY_AGENT_API_KEY="")
    from scripts.start_collab_v1 import prepare
    from app.config import get_settings
    from test_collab_automatic import _import_ct

    # Seed only the temporary library. Provision separate credentials for the team.
    prepare(folder, preassigned=False)
    _import_ct(get_settings())
    from app.platform import provision
    from app import db
    from contextlib import closing
    with closing(db.connect(folder / "app.db")) as conn, db.transaction(conn):
        conn.execute("DELETE FROM collab_users")
    credentials = provision(get_settings())
    from app.main import app

    for name, password in credentials.items():
        print(name, password, flush=True)
    uvicorn.run(app, host="127.0.0.1", port=18092, access_log=False, proxy_headers=False)
