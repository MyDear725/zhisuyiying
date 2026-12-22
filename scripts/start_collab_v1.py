"""Launch the actual v1 API on loopback with a separate, persistent synthetic dataset."""
import argparse
import os
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from starlette.middleware.cors import CORSMiddleware

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def prepare(folder, preassigned):
    """Publish the dataset only after every provisioning step has succeeded."""
    from app.collab.seed import seed_demo
    from app.config import get_settings

    if folder.exists():
        if not (folder / "app.db").is_file() or not (folder / ".synthetic").is_file():
            raise SystemExit("该目录不是完整的联调库，请换一个 --instance 编号。")
        return {}
    folder.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder.parent) as tmp:
        stage = Path(tmp) / "demo"
        settings = replace(get_settings(), data_dir=stage, db_path=stage / "app.db")
        credentials = seed_demo(settings, preassigned=preassigned)
        (stage / ".synthetic").touch()
        stage.rename(folder)
        return credentials


def main():
    parser = argparse.ArgumentParser(description="智溯医影 · 启动首轮合成病例联调后端")
    parser.add_argument("--port", type=int, default=8092)
    parser.add_argument("--unassigned", action="store_true", help="使用另一个库，从管理员新建项目开始")
    parser.add_argument("--instance", type=int, default=1, help="指定联调库编号，更换新编号可从头开始")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or args.instance < 1:
        parser.error("端口或联调库编号无效")
    mode = "dispatch" if args.unassigned else "draft"
    folder = ROOT / ".run" / "collab-v1" / f"{mode}-{args.instance}"
    os.environ.update(ZSYY_DATA_DIR=str(folder), ZSYY_DB_PATH=str(folder / "app.db"),
                      ZSYY_FRONTEND_DIST=str(folder / "no-dist"), ZSYY_AGENT_API_KEY="")
    credentials = prepare(folder, not args.unassigned)
    if credentials:
        print("已生成本机测试账号，口令只显示一次，请妥善保管。")
        for login, password in credentials.items():
            print(f"{login:<10} {password}")
    else:
        print("继续使用原联调记录和口令。需要全新测试账号时请换一个 --instance 编号。")
    print(f"联调库  {folder}")
    print(f"接口文档  http://127.0.0.1:{args.port}/docs", flush=True)
    # Only the dedicated synthetic launcher allows cross-port loopback development clients.
    from app.main import app

    service = CORSMiddleware(app, allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?",
                             allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"])
    uvicorn.run(service, host="127.0.0.1", port=args.port, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
