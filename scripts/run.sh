#!/usr/bin/env bash
# Lance PolyDroid et ouvre l'interface dans une fenêtre de navigateur.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

PORT="${POLYDROID_PORT:-8765}"
URL="http://127.0.0.1:${PORT}"
OPEN_BROWSER="${POLYDROID_NO_BROWSER:-0}"

if ! command -v waydroid >/dev/null 2>&1; then
  echo "Avertissement : waydroid est introuvable. L'interface s'ouvrira en mode limité." >&2
fi

# Choisit un port libre si le port par défaut est occupé par autre chose.
port_free() {
  python3 - "$1" <<'PY'
import socket, sys
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    s.bind(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(1)
finally:
    s.close()
PY
}
healthy() {
  python3 - "$1" <<'PYTHON'
import json, sys, urllib.request
try:
    with urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/api/health", timeout=0.5) as response:
        data = json.load(response)
    sys.exit(0 if data.get("app") == "PolyDroid" and data.get("ok") is True else 1)
except Exception:
    sys.exit(1)
PYTHON
}

SERVER_PID=""
free=""
for candidate in $(seq "$PORT" $((PORT + 20))); do
  if port_free "$candidate"; then
    free="$candidate"
    break
  elif [[ -z "${POLYDROID_HOME:-}" ]] && healthy "$candidate"; then
    PORT="$candidate"
    break
  fi
done

if [[ -n "$free" ]]; then
  PORT="$free"
  export POLYDROID_PORT="$PORT"
  python3 -m polydroid.server --host 127.0.0.1 --port "$PORT" &
  SERVER_PID=$!
  trap 'kill "$SERVER_PID" 2>/dev/null || true; wait "$SERVER_PID" 2>/dev/null || true' EXIT
  trap 'exit 1' INT TERM
  for _ in $(seq 1 40); do
    kill -0 "$SERVER_PID" 2>/dev/null || break
    healthy "$PORT" && break
    sleep 0.15
  done
fi
if ! healthy "$PORT" || { [[ -n "$SERVER_PID" ]] && ! kill -0 "$SERVER_PID" 2>/dev/null; }; then
  echo "Impossible de joindre PolyDroid sur le port $PORT." >&2
  exit 1
fi
URL="http://127.0.0.1:${PORT}"

if [[ "${OPEN_BROWSER}" != "1" ]]; then
  BROWSER_APP=""
  if command -v google-chrome-stable >/dev/null 2>&1; then
    BROWSER_APP="google-chrome-stable"
  elif command -v chromium >/dev/null 2>&1; then
    BROWSER_APP="chromium"
  elif command -v chromium-browser >/dev/null 2>&1; then
    BROWSER_APP="chromium-browser"
  fi

  if [[ -n "${BROWSER_APP}" ]]; then
    "${BROWSER_APP}" --app="${URL}" --class=PolyDroid --name=PolyDroid \
      --window-size=1440,920 --user-data-dir="${XDG_DATA_HOME:-$HOME/.local/share}/polydroid/browser-profile" \
      >/dev/null 2>&1 &
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "${URL}" >/dev/null 2>&1 &
  else
    echo "Ouvrez ${URL} dans votre navigateur."
  fi
fi

echo "PolyDroid est lancé sur ${URL}"
if [[ -n "$SERVER_PID" ]]; then
  wait "$SERVER_PID"
fi
