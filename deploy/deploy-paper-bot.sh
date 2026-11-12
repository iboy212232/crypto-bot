#!/usr/bin/env bash
set -euo pipefail

SOURCE_DIR="$(cd "${1:-$(dirname "$0")/..}" && pwd)"
REVISION="${2:-$(git -C "$SOURCE_DIR" rev-parse HEAD)}"
if [[ ! "$REVISION" =~ ^[[:alnum:]_.-]+$ ]]; then
  echo "Invalid revision identifier" >&2
  exit 2
fi

ROOT="$HOME/cryptobot-paper"
STATE="$ROOT/state"
RELEASES="$ROOT/releases"
mkdir -p "$STATE" "$RELEASES" "$HOME/.config/systemd/user"

# Keep credentials and runtime artifacts out of immutable code releases.
if [[ ! -e "$ROOT/.env" ]]; then
  cat > "$ROOT/.env" <<'EOF'
# Optional local configuration. LIVE_MODE is forced to quote by systemd.
LIVE_MODE=quote
EOF
  chmod 600 "$ROOT/.env"
fi

export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"
if ! systemctl --user show-environment >/dev/null 2>&1; then
  echo "systemd --user is unavailable; run this runner as the service user and enable lingering." >&2
  exit 1
fi

release="$(mktemp -d "$RELEASES/${REVISION:0:12}.XXXXXX")"
tar -C "$SOURCE_DIR" \
  --exclude='./.git' --exclude='./.env' --exclude='./.env.*' \
  --exclude='./venv' --exclude='./.venv' --exclude='./__pycache__' \
  --exclude='*.pyc' --exclude='./ml/data' --exclude='./ml/models' \
  --exclude='./archives' -cf - . | tar -C "$release" -xf -

mkdir -p "$STATE/ml-data" "$STATE/ml-models" "$release/ml"
ln -s "$STATE/ml-data" "$release/ml/data"
ln -s "$STATE/ml-models" "$release/ml/models"
ln -s "$ROOT/.env" "$release/.env"

if [[ ! -x "$ROOT/venv/bin/python" ]]; then
  python3 -m venv "$ROOT/venv"
fi
"$ROOT/venv/bin/python" -m pip install -r "$release/requirements.txt" \
  -r "$release/ml/requirements-ml.txt"

link_tmp="$ROOT/.current.$$"
ln -s "$release" "$link_tmp"
mv -Tf "$link_tmp" "$ROOT/current"

install -m 0644 "$release/deploy/cryptobot-paper.service" \
  "$HOME/.config/systemd/user/cryptobot-paper.service"
systemctl --user daemon-reload
systemctl --user enable cryptobot-paper.service
systemctl --user restart cryptobot-paper.service
systemctl --user is-active --quiet cryptobot-paper.service
echo "QUOTE paper bot deployed from $REVISION and is active."
