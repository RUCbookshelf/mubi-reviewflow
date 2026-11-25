#!/bin/bash
# 一键启动 Co-Bookshelf（FastAPI 后端 :8613 + 静态前端 :8614）
# 注意：生产环境请把两个端口置于同一反向代理（nginx/Caddy）之后并启用 TLS（HTTPS），
#       同时用环境变量 COBOOKSHELF_CORS_ORIGINS 配置准确的同源地址。
# MM7-05：依赖文件是 build/requirements-app.txt（仓库根目录没有 requirements.txt）；
#         后台服务退出时终止另一个服务，并返回退出状态。
set -e
cd "$(dirname "$0")/.."
if [ ! -x .venv/bin/python ]; then
  echo "[cobookshelf] 缺少 .venv，请先创建 Python 3.12 虚拟环境" >&2
  exit 1
fi
if [ ! -x .venv/bin/uvicorn ]; then
  echo "[cobookshelf] 缺少 .venv/bin/uvicorn，无法启动后端（请先 pip install -r build/requirements-app.txt）" >&2
  exit 1
fi
.venv/bin/pip install -q -r build/requirements-app.txt
backend_pid=
frontend_pid=
cleanup() {
  trap - EXIT INT TERM
  [ -z "$backend_pid" ] || kill "$backend_pid" 2>/dev/null || :
  [ -z "$frontend_pid" ] || kill "$frontend_pid" 2>/dev/null || :
  [ -z "$backend_pid" ] || wait "$backend_pid" 2>/dev/null || :
  [ -z "$frontend_pid" ] || wait "$frontend_pid" 2>/dev/null || :
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
.venv/bin/uvicorn custom_backend.main:app --host 0.0.0.0 --port 8613 --reload --no-proxy-headers &  # R6-S1：peer 计数维度不被 XFF 改写
backend_pid=$!
python3 -m http.server 8614 -d custom_frontend &
frontend_pid=$!
echo "Backend: http://localhost:8613/api"
echo "Frontend: http://localhost:8614"
while :; do
  ended=0
  status=0
  if ! kill -0 "$backend_pid" 2>/dev/null; then
    if wait "$backend_pid"; then :; else status=$?; fi
    backend_pid=
    ended=1
  fi
  if ! kill -0 "$frontend_pid" 2>/dev/null; then
    if wait "$frontend_pid"; then :; else
      frontend_status=$?
      [ "$status" -ne 0 ] || status=$frontend_status
    fi
    frontend_pid=
    ended=1
  fi
  [ "$ended" -eq 0 ] || exit "$status"
  sleep 0.2
done
