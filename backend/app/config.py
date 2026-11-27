"""运行配置：路径、环境变量与数据集配置。

环境变量（可写入项目根目录 .env，见 .env.example）：
  ZSYY_DATA_DIR       数据目录（默认 <项目>/data）
  ZSYY_DB_PATH        SQLite 数据库路径（默认 <数据目录>/app.db）
  ZSYY_CONFIG_PATH    数据集配置 JSON（默认 <项目>/config/dataset_config.json）
  ZSYY_MAX_BODY_BYTES 单个请求体上限（默认 2 MiB）
  ZSYY_FRONTEND_DIST  前端构建产物目录（默认 <项目>/frontend/dist）
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv(path: Path) -> None:
    """极简 .env 解析（不覆盖已存在的环境变量），避免额外依赖。"""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(PROJECT_ROOT / ".env")


def _path_env(name: str, default: Path) -> Path:
    value = os.environ.get(name)
    if not value:
        return default
    p = Path(value)
    return p if p.is_absolute() else (PROJECT_ROOT / p)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    db_path: Path
    config_path: Path
    frontend_dist: Path
    max_body_bytes: int
    # 数据集存储子目录：默认数据集（海马）沿用 data/raw、data/derived；
    # 其他数据集使用 data/raw/<id>、data/derived/<id>（见 app/datasets.py 的 settings_for）
    layout: str = ""
    dataset_id: str = ""

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw" / self.layout if self.layout else self.data_dir / "raw"

    @property
    def derived_dir(self) -> Path:
        return self.data_dir / "derived" / self.layout if self.layout else self.data_dir / "derived"

    @property
    def cases_dir(self) -> Path:
        return self.derived_dir / "cases"

    @property
    def retrieval_dir(self) -> Path:
        return self.derived_dir / "retrieval"

    @property
    def report_path(self) -> Path:
        return self.derived_dir / "init_report.json"


def get_settings() -> Settings:
    data_dir = _path_env("ZSYY_DATA_DIR", PROJECT_ROOT / "data")
    return Settings(
        data_dir=data_dir,
        db_path=_path_env("ZSYY_DB_PATH", data_dir / "app.db"),
        config_path=_path_env("ZSYY_CONFIG_PATH", PROJECT_ROOT / "config" / "dataset_config.json"),
        frontend_dist=_path_env("ZSYY_FRONTEND_DIST", PROJECT_ROOT / "frontend" / "dist"),
        max_body_bytes=int(os.environ.get("ZSYY_MAX_BODY_BYTES", str(2 * 1024 * 1024))),
    )


@lru_cache(maxsize=4)
def _load_config_cached(path: str, mtime: float) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_dataset_config(settings: Settings | None = None) -> dict:
    s = settings or get_settings()
    return _load_config_cached(str(s.config_path), s.config_path.stat().st_mtime)
