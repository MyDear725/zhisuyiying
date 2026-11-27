#!/usr/bin/env bash
# 端到端测试：使用临时数据库副本启动后端（不影响真实学习记录），运行 Playwright，结束后停止服务。
# 前置：已运行 scripts/init_data.py 且已构建前端（frontend/dist）。
# 环境变量：PYTHON（默认 backend/.venv 或 python3）、E2E_PORT（默认 8010）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
PORT="${E2E_PORT:-8010}"
PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  if [ -x "$ROOT/.venv/bin/python" ]; then PY="$ROOT/.venv/bin/python"; else PY=python3; fi
fi
TMP="$(mktemp -d)"
trap 'kill ${SRV:-0} 2>/dev/null || true; rm -rf "$TMP"' EXIT
"$PY" - "$ROOT/data/app.db" "$TMP/e2e.db" <<'PYEOF'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2]); src.backup(dst)
dst.execute("PRAGMA foreign_keys=OFF")
for t in ("hint_usages", "scores", "attempt_masks", "attempts", "bookmarks"): dst.execute(f"DELETE FROM {t}")
dst.commit()
PYEOF
cd "$ROOT/backend"
ZSYY_DB_PATH="$TMP/e2e.db" "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" > "$TMP/server.log" 2>&1 &
SRV=$!
for i in $(seq 1 40); do curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null && break; sleep 0.5; done
cd "$HERE"
mkdir -p "$ROOT/docs/screenshots"
E2E_BASE_URL="http://127.0.0.1:$PORT" npx playwright test "$@"
