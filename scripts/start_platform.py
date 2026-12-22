"""Start the integrated local workbench with a separate authenticated team store."""
import argparse
from pathlib import Path
import sys

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.config import get_settings
from app.platform import provision


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8078)
    parser.add_argument("--init-only", action="store_true")
    args = parser.parse_args()
    accounts = provision(get_settings())
    if accounts:
        print("首次初始化，请在本机妥善保存以下账号口令，仅显示本次。")
        for username, password in accounts.items():
            print(username, password, flush=True)
    if not args.init_only:
        from app.main import app
        uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
