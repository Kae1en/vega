#!/data/data/com.termux/files/usr/bin/bash
# Termux helper.   ./termux.sh setup   -> install everything (once)
#                  ./termux.sh dev     -> plain dev server on 127.0.0.1:8000 in the foreground (no tunnel)
#                  ./termux.sh run     -> start the gateway in the background on 0.0.0.0:8000 (no tunnel)
#                  ./termux.sh stop    -> stop the gateway
# Keep this folder in Termux's home (~), not /sdcard: SQLite needs real file locking and chmod.
set -u
umask 077
cd "$(dirname "$0")"
LOG_DIR="$PWD/data"
mkdir -p "$LOG_DIR"

setup() {
  set -e
  pkg update -y
  pkg install -y python
  # pydantic-core is the one dependency with native code. Try the prebuilt Termux package first.
  if ! python -c "import pydantic_core" 2>/dev/null; then
    pkg install -y python-pydantic 2>/dev/null || true
  fi
  if ! python -c "import pydantic_core" 2>/dev/null; then
    echo ">> No prebuilt pydantic. Building it from source (Rust). This can take 10-20 minutes."
    pkg install -y rust binutils make clang
    export ANDROID_API_LEVEL="$(getprop ro.build.version.sdk)"
    pip install pydantic
  fi
  pip install -r requirements-termux.txt
  python -c "import app.main" && echo ">> Setup OK. Next: GATEWAY_ADMIN_PASSWORD='your-strong-password' ./termux.sh run"
}

stop() {
  for f in gateway tunnel; do
    [ -f "$LOG_DIR/$f.pid" ] && kill "$(cat "$LOG_DIR/$f.pid")" 2>/dev/null && rm -f "$LOG_DIR/$f.pid"
  done
  command -v termux-wake-unlock >/dev/null && termux-wake-unlock
  echo "stopped"
}

run() {
  stop >/dev/null 2>&1
  if [ ! -f "$LOG_DIR/gateway.db" ] && [ -z "${GATEWAY_ADMIN_PASSWORD:-}" ]; then
    echo "First start: set an admin password:"
    echo "  GATEWAY_ADMIN_PASSWORD='...' ./termux.sh run"
    exit 1
  fi
  command -v termux-wake-lock >/dev/null && termux-wake-lock   # stop Android from freezing Termux
  export GATEWAY_COOKIE_SECURE=0 GATEWAY_TRUST_PROXY=0 GATEWAY_HOST="${GATEWAY_HOST:-0.0.0.0}" GATEWAY_PORT="${GATEWAY_PORT:-8000}"
  # Fully detach from this shell (its own session/process group) so the server
  # survives when the launching terminal or tool call exits.
  if command -v setsid >/dev/null; then
    setsid -f python run.py > "$LOG_DIR/gateway.log" 2>&1 < /dev/null
  else
    nohup python run.py > "$LOG_DIR/gateway.log" 2>&1 < /dev/null &
  fi
  sleep 0.4
  pgrep -f "python run.py" | head -1 > "$LOG_DIR/gateway.pid"
  for _ in $(seq 1 60); do
    curl -s -o /dev/null "http://127.0.0.1:$GATEWAY_PORT/healthz" && break
    sleep 0.5
  done
  curl -s "http://127.0.0.1:$GATEWAY_PORT/healthz" >/dev/null || { echo "Gateway failed to start:"; tail -20 "$LOG_DIR/gateway.log"; exit 1; }
  echo
  echo "Gateway is live:  http://127.0.0.1:$GATEWAY_PORT"
  for ip in $(ifconfig 2>/dev/null | grep -oE 'inet [0-9.]+' | awk '{print $2}' | grep -v '^127\.'); do
    echo "LAN address:      http://$ip:$GATEWAY_PORT"
  done
  echo "OpenAI base URL:  http://<host>:$GATEWAY_PORT/v1"
  echo "Admin login:      user '${GATEWAY_ADMIN_USER:-admin}' (password as set on first start)"
  echo "Stop with:        ./termux.sh stop"
}

dev() {
  # Plain dev server, foreground, no tunnel. Ctrl+C stops it.
  # Open http://127.0.0.1:8000 in the phone's browser. LAN access: GATEWAY_HOST=0.0.0.0 ./termux.sh dev
  command -v termux-wake-lock >/dev/null && termux-wake-lock
  export GATEWAY_HOST="${GATEWAY_HOST:-127.0.0.1}" GATEWAY_PORT="${GATEWAY_PORT:-8000}"
  python run.py
  command -v termux-wake-unlock >/dev/null && termux-wake-unlock
}

case "${1:-}" in
  setup) setup ;;
  dev) dev ;;
  run) run ;;
  stop) stop ;;
  *) echo "usage: $0 {setup|dev|run|stop}"; exit 1 ;;
esac
