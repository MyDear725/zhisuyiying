#!/usr/bin/env bash
# 智溯医影 一键启动（Linux / macOS）
#   ./start.sh                     首次运行：创建虚拟环境、安装依赖、下载并初始化数据、启动服务
#   ARCHIVE=/path/Task04_Hippocampus.tar ./start.sh   使用本地数据包（不下载）
#   BUILD_FRONTEND=1 ./start.sh    强制从源码重新构建前端（需要 Node.js 18+）
#   ZSYY_IMAGING_ONLY=1 ./start.sh   直接进入标注工作台，启动时跳过学习题库下载
#   ZSYY_HOST=127.0.0.1 ZSYY_PORT=8000   服务地址（默认只监听本机；局域网演示用 ZSYY_HOST=0.0.0.0）
#   注意：不使用 HOST/PORT 变量名，因为部分系统 shell 会预设 HOST=主机名
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"
HOST="${ZSYY_HOST:-127.0.0.1}"
PORT="${ZSYY_PORT:-8000}"

pick_python() {
  for c in "${PYTHON:-}" python3.12 python3.11 python3; do
    [ -z "$c" ] && continue
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if (3,11) <= sys.version_info[:2] <= (3,12) else 1)' 2>/dev/null; then
      echo "$c"; return 0
    fi
  done
  return 1
}

if [ ! -x .venv/bin/python ]; then
  PY="$(pick_python)" || { echo "需要 Python 3.11 或 3.12（可用 PYTHON=/path/to/python 指定）"; exit 1; }
  echo "[1/4] 创建虚拟环境 .venv（$("$PY" --version)）"
  "$PY" -m venv .venv
fi
VPY="$ROOT/.venv/bin/python"
if [ ! -f .venv/.deps-installed ] || [ backend/requirements.lock.txt -nt .venv/.deps-installed ]; then
  echo "[2/4] 安装后端依赖（锁定版本）"
  "$VPY" -m pip install --upgrade pip >/dev/null
  "$VPY" -m pip install -r backend/requirements.lock.txt
  touch .venv/.deps-installed
fi

if [ "${BUILD_FRONTEND:-0}" = "1" ] || [ ! -f frontend/dist/index.html ]; then
  command -v npm >/dev/null 2>&1 || { echo "未找到 npm：请安装 Node.js 18+，或使用压缩包中预构建的 frontend/dist"; exit 1; }
  echo "[3/4] 构建前端"
  (cd frontend && npm ci && npm run build)
else
  echo "[3/4] 使用已构建的前端 frontend/dist（BUILD_FRONTEND=1 可重新构建）"
fi

if [ "${ZSYY_IMAGING_ONLY:-0}" = "1" ]; then
  echo "[4/4] 启动标注工作台，可在页面导入本地影像"
elif [ ! -f data/app.db ] || [ ! -f data/derived/init_report.json ]; then
  echo "[4/4] 初始化数据（下载约 28 MB 并校验、建立题库与检索索引，约 1 分钟）"
  if [ -n "${ARCHIVE:-}" ]; then "$VPY" scripts/init_data.py --archive "$ARCHIVE"; else "$VPY" scripts/init_data.py; fi
else
  echo "[4/4] 数据已初始化（重新导入：.venv/bin/python scripts/init_data.py）"
fi

"$VPY" scripts/start_platform.py --init-only
echo "启动服务：http://$HOST:$PORT  （Ctrl+C 停止）"
cd backend
exec "$VPY" -m uvicorn app.main:app --host "$HOST" --port "$PORT"
