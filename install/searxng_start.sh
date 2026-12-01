#!/usr/bin/env bash
# Start SearXNG (Granian, WSGI) on 127.0.0.1:8888 unless it already answers.
#   searxng_start.sh            start when down
#   searxng_start.sh --restart  stop, then start (after settings.yml or the engine code changed)
set -uo pipefail

DIR="${SMF_SEARXNG_DIR:-$HOME/workspace/searxng-test}"
PORT="${SMF_SEARXNG_PORT:-8888}"
URL="http://127.0.0.1:${PORT}"

up() { curl -fsS -m 5 -o /dev/null "${URL}/config" 2>/dev/null; }

if [ "${1:-}" != "--restart" ] && up; then
  echo "searxng: already running at ${URL}"
  exit 0
fi

if [ ! -x "${DIR}/venv/bin/granian" ] || [ ! -f "${DIR}/settings.yml" ]; then
  echo "searxng: not installed in ${DIR} (run install/install_searxng.sh)" >&2
  exit 1
fi

# stop whatever serves the app now (this user's processes only)
if [ -f "${DIR}/searxng.pid" ]; then kill "$(cat "${DIR}/searxng.pid")" 2>/dev/null || true; fi
pkill -u "$(id -u)" -f 'granian.*searx\.webapp:app' 2>/dev/null || true
for _ in 1 2 3 4 5; do up || break; sleep 1; done

cd "${DIR}/searxng-src" || exit 1
SEARXNG_SETTINGS_PATH="${DIR}/settings.yml" SEARXNG_PORT="${PORT}" SEARXNG_BIND_ADDRESS="127.0.0.1" \
  nohup "${DIR}/venv/bin/granian" --interface wsgi --host 127.0.0.1 --port "${PORT}" --workers 1 searx.webapp:app \
  >> "${DIR}/searxng.log" 2>&1 &
echo $! > "${DIR}/searxng.pid"

for _ in $(seq 1 30); do
  if up; then echo "searxng: started at ${URL} (pid $(cat "${DIR}/searxng.pid"))"; exit 0; fi
  sleep 1
done
echo "searxng: did not answer within 30 s; last log lines:" >&2
tail -n 15 "${DIR}/searxng.log" >&2
exit 1
