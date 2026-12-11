#!/usr/bin/env bash
# Install and run SearXNG (open-source metasearch, AGPL-3.0) for Ellie's web_search tool.
#
#   scripts/searxng.sh install   # once: download, create a Python environment, write settings
#   scripts/searxng.sh start     # run it on http://127.0.0.1:8888 (this machine only)
#
# Then add this line to ~/.openellie/config.toml and restart the brain:
#   search_url = "http://127.0.0.1:8888"
#
# Everything goes under ~/.openellie/searxng (or $OPENELLIE_HOME/searxng). Nothing else is touched.
set -euo pipefail

HOME_DIR="${OPENELLIE_HOME:-$HOME/.openellie}"
DIR="$HOME_DIR/searxng"
SRC="$DIR/src"
VENV="$DIR/venv"
SETTINGS="$DIR/settings.yml"
REPO="https://github.com/searxng/searxng"
COMMIT="810901eb5"   # the version tested with Ellie. Update on purpose, not by accident.
PORT="${SEARXNG_PORT:-8888}"

python_bin() {
  for candidate in python3.13 python3.12 python3.14 python3.15 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1 &&
       "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      command -v "$candidate"; return
    fi
  done
  echo "Need Python 3.11 or newer." >&2; exit 1
}

install() {
  mkdir -p "$DIR"; chmod 700 "$HOME_DIR" "$DIR"
  if [ ! -d "$SRC/.git" ]; then
    git clone --quiet "$REPO" "$SRC"
  fi
  git -C "$SRC" fetch --quiet origin
  git -C "$SRC" checkout --quiet "$COMMIT"
  if [ ! -x "$VENV/bin/python" ]; then
    "$(python_bin)" -m venv "$VENV"
  fi
  "$VENV/bin/python" -m pip install --quiet --upgrade pip
  "$VENV/bin/python" -m pip install --quiet -r "$SRC/requirements.txt"
  if [ ! -f "$SETTINGS" ]; then
    (umask 077; "$VENV/bin/python" - "$SETTINGS" "$PORT" <<'PY'
import secrets, sys
path, port = sys.argv[1], sys.argv[2]
open(path, "w").write(f"""use_default_settings: true
general:
  instance_name: "Ellie search"
  debug: false
search:
  safe_search: 1
  formats:
    - html
    - json
server:
  bind_address: "127.0.0.1"
  port: {port}
  secret_key: "{secrets.token_hex(32)}"
  limiter: false
  image_proxy: false
""")
PY
    )
  fi
  chmod 600 "$SETTINGS"
  echo "Installed in $DIR (commit $COMMIT)."
  echo "Start it with: scripts/searxng.sh start"
}

start() {
  [ -x "$VENV/bin/python" ] || { echo "Not installed. Run: scripts/searxng.sh install" >&2; exit 1; }
  echo "SearXNG on http://127.0.0.1:$PORT (Ctrl+C to stop)"
  cd "$SRC"
  SEARXNG_SETTINGS_PATH="$SETTINGS" PYTHONPATH="$SRC" exec "$VENV/bin/python" -m searx.webapp
}

case "${1:-}" in
  install) install ;;
  start) start ;;
  *) echo "Usage: $0 install|start" >&2; exit 2 ;;
esac
