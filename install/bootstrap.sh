#!/usr/bin/env bash
# First install on a Muse machine, run from the git clone:
#   git clone <repo url> ~/workspace/shotfinder-repo
#   bash ~/workspace/shotfinder-repo/install/bootstrap.sh
# Safe to run again. Everything goes under ~/workspace (the only folder that survives a replaced VM). No apt, no sudo.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATE="${SMF_STATE:-$HOME/workspace/shotfinder-state}"
INSTALL="${SMF_INSTALL:-$HOME/workspace/custom-skills/shot_media_finder}"
PY="${STATE}/venv/bin/python"

mkdir -p "$STATE" "${SMF_OUT:-$HOME/workspace/shotfinder-out}" "$(dirname "$INSTALL")"

echo "== 1/4 Python packages for the skill (${STATE}/venv)"
[ -x "$PY" ] || python3 -m venv "${STATE}/venv"
"$PY" -m pip install -q -U pip wheel
"$PY" -m pip install -q -r "${REPO}/requirements.txt"

echo "== 2/4 SearXNG"
SMF_STATE="$STATE" bash "${REPO}/install/install_searxng.sh"

echo "== 3/4 install the skill folder from the committed version (offline tests, engines, smoke test)"
"$PY" "${REPO}/scripts/update.py" apply --repo "$REPO" --install "$INSTALL" --no-fetch

echo "== 4/4 full check (engine registry, live queries, YouTube probe, step timings)"
"$PY" "${INSTALL}/scripts/doctor.py" full || true

echo
echo "Installed at ${INSTALL}. Read the doctor report above: 'problems' must be empty and 'registry.pass' true."
