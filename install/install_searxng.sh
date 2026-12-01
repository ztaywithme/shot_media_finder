#!/usr/bin/env bash
# Install SearXNG in a Python venv under ~/workspace/searxng-test. Safe to run again: finished parts are skipped.
# Everything stays in the home folder (a replaced VM keeps only that). No apt.
set -euo pipefail

DIR="${SMF_SEARXNG_DIR:-$HOME/workspace/searxng-test}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE="${SMF_STATE:-$HOME/workspace/shotfinder-state}"
PY="${STATE}/venv/bin/python"; [ -x "$PY" ] || PY=python3

mkdir -p "$DIR"
cd "$DIR"

echo "[1/5] venv"
[ -x venv/bin/python ] || python3 -m venv venv

echo "[2/5] source"
[ -d searxng-src/.git ] || git clone --depth 1 https://github.com/searxng/searxng searxng-src

echo "[3/5] packages (requirements-server.txt brings Granian)"
if [ ! -x venv/bin/granian ]; then
  venv/bin/python -m pip install -q -U pip setuptools wheel pyyaml
  venv/bin/python -m pip install -q -r searxng-src/requirements.txt -r searxng-src/requirements-server.txt
fi

echo "[4/5] settings.yml"
FRESH=0
if [ ! -f settings.yml ]; then
  cp searxng-src/searx/settings.yml settings.yml
  cp settings.yml settings.yml.orig
  FRESH=1
fi

echo "[5/5] DuckDuckGo HTTP 202 patch"
"$PY" "${HERE}/patch_ddg.py" "${DIR}/searxng-src" || echo "      (patch not applied, see the message above; the install continues)"

# port, bind address, limiter, secret_key, formats: only on a settings.yml this script created
if [ "$FRESH" = "1" ]; then
  "$PY" "${HERE}/apply_engines.py" --base --no-restart
fi

bash "${HERE}/searxng_start.sh" --restart
