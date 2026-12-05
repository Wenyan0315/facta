#!/usr/bin/env bash
# Facta 一键启动（源码 editable 安装）。
#
#   bash scripts/start.sh             # 有 key 走真实模型；无 key 自动 mock（显眼警告）
#   bash scripts/start.sh --mock      # 强制 mock：不需要 key，回复为脚本化
#   bash scripts/start.sh --real      # 强制真实模型：缺 key 时明确报错，不自动降级
#   bash scripts/start.sh --with-rag  # 额外安装 [rag]（chromadb / httpx / html2text）
#   bash scripts/start.sh --port 8001 # 换端口（等价于 FACTA_SERVER_PORT=8001）
#   bash scripts/start.sh --no-install
#
# server 本身（python -m facta.server）仍保持诚实报错；自动 mock 只发生在脚本里。
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

MODE=auto
PORT=""
WITH_RAG=0
INSTALL=1
FALLBACK_WARNING=0

usage() {
  sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
  case "$1" in
    --mock) MODE=mock ;;
    --real) MODE=real ;;
    --port)
      [ $# -ge 2 ] || { echo "错误：--port 需要一个端口号"; exit 2; }
      PORT="$2"
      shift
      ;;
    --port=*) PORT="${1#*=}" ;;
    --with-rag) WITH_RAG=1 ;;
    --no-install) INSTALL=0 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "错误：未知参数 $1"; usage; exit 2 ;;
  esac
  shift
done

PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "错误：找不到 ${PYTHON}。请先安装 Python 3.11 或 3.12。"
  exit 2
fi

"$PYTHON" - <<'PY'
import sys
if sys.version_info[:2] < (3, 11):
    sys.exit(f"错误：需要 Python 3.11+，当前是 {sys.version.split()[0]}")
PY

if [ ! -x .venv/bin/python ]; then
  echo "创建虚拟环境 .venv（$("$PYTHON" -c 'import sys; print(sys.version.split()[0])')）..."
  "$PYTHON" -m venv .venv
fi
PY=".venv/bin/python"

extras="web"
[ "$WITH_RAG" = "1" ] && extras="web,rag"

need_install=0
if ! "$PY" -c 'import facta, fastapi, uvicorn' >/dev/null 2>&1; then
  need_install=1
fi
if [ "$WITH_RAG" = "1" ] && ! "$PY" -c 'import chromadb, httpx, html2text' >/dev/null 2>&1; then
  need_install=1
fi

if [ "$INSTALL" = "1" ] && [ "$need_install" = "1" ]; then
  echo "安装依赖（.[${extras}]）..."
  "$PY" -m pip install -e ".[${extras}]"
elif [ "$INSTALL" = "0" ] && [ "$need_install" = "1" ]; then
  echo "错误：--no-install 但当前环境缺少 facta / fastapi / uvicorn（或 [rag]）。"
  echo "      先不带 --no-install 运行一次，让脚本完成安装。"
  exit 2
else
  echo "依赖已就绪（跳过安装）。"
fi

if [ ! -f .env ] && [ -f .env.example ]; then
  cp .env.example .env
  echo "已从 .env.example 创建 .env；请在需要真实模型时填入 API key。"
fi

dotenv_value() {
  "$PY" - "$1" <<'PY'
import sys
try:
    from dotenv import dotenv_values
except ImportError:
    sys.exit(0)
print(dotenv_values(".env").get(sys.argv[1], "") or "")
PY
}

if [ -n "${FACTA_PROVIDER:-}" ]; then
  provider="$FACTA_PROVIDER"
else
  provider="$(dotenv_value FACTA_PROVIDER)"
  provider="${provider:-deepseek}"
fi

if [ "$MODE" = "mock" ]; then
  provider=mock
elif [ "$MODE" = "real" ]; then
  case "$provider" in
    mock|echo|repeat) provider=deepseek ;;
  esac
fi

case "$provider" in
  mock|echo|repeat) teaching=1 ;;
  *) teaching=0 ;;
esac

key_name=""
if [ "$teaching" = "0" ]; then
  key_name="$("$PY" - "$provider" <<'PY'
import sys
from facta.core.llm import PROVIDERS
cfg = PROVIDERS.get(sys.argv[1])
print(f"{cfg['prefix']}_API_KEY" if cfg else "")
PY
)"
  if [ -z "$key_name" ]; then
    echo "错误：未知的模型供应商 FACTA_PROVIDER=${provider}。"
    echo "      可用：mock、deepseek、deepseek-flash、siliconflow、openai、qwen、zhipu、moonshot。"
    exit 2
  fi
fi

has_key() {
  local name="$1"
  if [ -n "${!name:-}" ]; then
    return 0
  fi
  [ -f .env ] && grep -Eq "^[[:space:]]*${name}[[:space:]]*=[[:space:]]*[^[:space:]#]+" .env
}

key_ok=1
if [ "$teaching" = "0" ] && ! has_key "$key_name"; then
  key_ok=0
fi

if [ "$MODE" = "real" ] && [ "$key_ok" = "0" ]; then
  echo "错误：FACTA_PROVIDER=${provider} 缺少 ${key_name}，无法连接真实模型。"
  echo "  1) 编辑 .env，填入 $key_name"
  echo "  2) 先看界面：bash scripts/start.sh --mock"
  exit 2
fi

if [ "$MODE" = "auto" ] && [ "$key_ok" = "0" ]; then
  provider=mock
  FALLBACK_WARNING=1
fi

if [ -z "$PORT" ]; then
  PORT="${FACTA_SERVER_PORT:-$(dotenv_value FACTA_SERVER_PORT)}"
  PORT="${PORT:-8000}"
fi
case "$PORT" in
  ''|*[!0-9]*)
    echo "错误：端口必须是数字，当前是 $PORT"
    exit 2
    ;;
esac

if ! "$PY" - "$PORT" <<'PY'
import socket
import sys

sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
try:
    sock.bind(("127.0.0.1", int(sys.argv[1])))
except OSError as exc:
    print(f"错误：127.0.0.1:{sys.argv[1]} 不可用（{exc}）")
    sys.exit(1)
finally:
    sock.close()
PY
then
  echo "  换端口：bash scripts/start.sh --port $((PORT + 1))"
  echo "  或：FACTA_SERVER_PORT=$((PORT + 1)) bash scripts/start.sh"
  exit 1
fi

export FACTA_PROVIDER="$provider"
export FACTA_SERVER_PORT="$PORT"

echo
echo "运行环境自检 ..."
if ! "$PY" -m facta doctor; then
  if [ "$MODE" = "mock" ] || [ "$FALLBACK_WARNING" = "1" ]; then
    echo
    echo "自检存在失败项；mock 模式仍会启动，请按上面的修复建议处理。"
  else
    echo
    echo "自检未通过，已中止启动。修好后重试，或用 --mock 先看界面。"
    exit 1
  fi
fi

if [ "$FALLBACK_WARNING" = "1" ]; then
  if [ -t 1 ]; then
    RED=$'\033[1;31m'
    NC=$'\033[0m'
  else
    RED=""
    NC=""
  fi
  echo
  printf '%s\n' "${RED}!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!${NC}"
  printf '%s\n' "${RED}  警告：没有检测到 ${key_name}（真实模型 key）${NC}"
  printf '%s\n' "${RED}  本次以 mock 模式启动：界面完整，但模型回复是脚本化的。${NC}"
  printf '%s\n' "${RED}  接真实模型：在 .env 填入 key，然后运行 bash scripts/start.sh --real${NC}"
  printf '%s\n' "${RED}!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!${NC}"
fi

echo
echo "Facta Web：http://127.0.0.1:${PORT}/tasks"
echo "对话入口：http://127.0.0.1:${PORT}/"
echo "模型：${provider}（mock = 脚本化，不调用真实模型）"
echo "按 Ctrl-C 停止。"
exec "$PY" -m facta.server
