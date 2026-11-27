"""生成源码压缩包 zhisuyiying-demo-source.zip（白名单打包，排除虚拟环境、依赖目录、数据、缓存、密钥）。

用法：python scripts/package.py [输出路径]
"""
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INCLUDE_DIRS = ["backend", "frontend", "e2e", "scripts", "config", "docs"]
INCLUDE_FILES = ["README.md", "start.sh", "start.ps1", ".env.example", ".gitignore"]
EXCLUDE_PARTS = {".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", "data", "results",
                 "test-results", ".git", ".mypy_cache"}
EXCLUDE_NAMES = {".env", "tsconfig.tsbuildinfo", ".DS_Store"}
EXCLUDE_SUFFIX = {".pyc", ".zip", ".db", ".tar", ".log"}


def wanted(p: Path) -> bool:
    rel = p.relative_to(ROOT)
    if any(part in EXCLUDE_PARTS for part in rel.parts):
        return False
    if p.name in EXCLUDE_NAMES or p.suffix in EXCLUDE_SUFFIX or p.name.startswith("._"):
        return False
    if p.name == "core" or (p.name.startswith("core.") and p.name[5:].isdigit()):  # 崩溃转储
        return False
    return p.is_file()


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent / "zhisuyiying-demo-source.zip"
    files = [ROOT / f for f in INCLUDE_FILES if (ROOT / f).is_file()]
    for d in INCLUDE_DIRS:
        files += sorted(p for p in (ROOT / d).rglob("*") if wanted(p))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            info = zipfile.ZipInfo.from_file(f, arcname=f"zhisuyiying/{f.relative_to(ROOT).as_posix()}")
            info.compress_type = zipfile.ZIP_DEFLATED
            if f.name.endswith(".sh"):
                info.external_attr = (0o755 & 0xFFFF) << 16
            with f.open("rb") as fh:
                z.writestr(info, fh.read())
    print(f"{out}  ({len(files)} 个文件, {out.stat().st_size / 1024:.0f} KiB)")


if __name__ == "__main__":
    main()
