"""YouTube's player script, named to yt-dlp up front.

yt-dlp learns which player script YouTube uses from a page: the watch page, else youtube.com/iframe_api. It needs the
script for two things: the signature timestamp it sends with every player request, and the n challenge of the formats.
On a Muse machine (2026-12-02) no such page could be fetched (the machine's proxy closed those connections) while
the player API was answered. yt-dlp 2026.11.23 then had no address for the script, and a call with a login ended in

* "expected string or bytes-like object, got 'NoneType'": it ran a regular expression over the address it never got;
* "The page needs to be reloaded": YouTube's answer to a player request that carries no signature timestamp, or an
  outdated one. Reproduced without a login from an address YouTube does not refuse, with a player 16 months old.

The extractor argument player_js_version=STS@ID gives yt-dlp both parts: it builds the script's address itself and
asks no page for it. The script itself (2.6 MB) is still downloaded by every call that reads formats.

The pin is the newer of
* what this machine learned by itself (refresh(): iframe_api names the player, the script names its timestamp), kept
  in <state>/yt_player.json;
* ytdlp.player.pin of the config, shipped with the skill and dated (pin_date).
YouTube stops accepting an old player after a while (how long is not documented). Its answer then is "The page needs
to be reloaded": ytdlp.call asks refresh() which player is current and tries once more with that one.

ytdlp.call names the player only when it must: while the watch page cannot be fetched from the machine, and after a
call with a login ended for want of a player. A call that gets its page is left to yt-dlp, which then uses the player
that page names.
"""
from __future__ import annotations

import calendar
import re
import time

from . import common as C

DEFAULTS = {
    'pin': '',                           # STS@ID; the shipped value is in config/thresholds.yml
    'pin_date': '',                      # the day that pin was read from YouTube, YYYY-MM-DD
    'base_url': 'https://www.youtube.com',
    'script_path': 'tv-player-ias.vflset/tv-player-ias.js',      # the variant yt-dlp takes by default ("tv")
    'timeout_s': 15,
    'retry_s': 900,                      # after a refresh, the next one waits this long (doctor.py full does not wait)
}
_PIN = re.compile(r'[0-9]{5,}@[0-9a-f]{8,}')                     # what yt-dlp accepts as player_js_version
_ID = re.compile(r'player\\?/([0-9a-fA-F]{8,})\\?/')             # as yt-dlp reads iframe_api
_STS = re.compile(r'(?:signatureTimestamp|sts)\s*:\s*([0-9]{5})')


def settings(cfg):
    return C.deep_merge(DEFAULTS, ((cfg or {}).get('ytdlp') or {}).get('player') or {})


def _path():
    return C.state_dir() / 'yt_player.json'


def _state():
    return C.read_json(_path()) or {}


def _day(text):
    """YYYY-MM-DD → seconds since the epoch (UTC); 0 when it is no date."""
    try:
        return float(calendar.timegm(time.strptime(str(text), '%Y-%m-%d')))
    except ValueError:
        return 0.0


def current(cfg):
    """The pin in use → {'pin', 'source': 'learned' | 'shipped', 'at'}, or None when there is none."""
    s, st, rows = settings(cfg), _state(), []
    if _PIN.fullmatch(str(st.get('pin') or '')):
        rows.append({'pin': str(st['pin']), 'source': 'learned', 'at': float(st.get('at') or 0)})
    if _PIN.fullmatch(str(s.get('pin') or '')):
        rows.append({'pin': str(s['pin']), 'source': 'shipped', 'at': _day(s.get('pin_date'))})
    return max(rows, key=lambda r: r['at']) if rows else None


def pin(cfg):
    got = current(cfg)
    return got['pin'] if got else None


def _fetch(url, timeout, max_bytes):
    """→ (text | None, report row). Plain HTTP as the skill's other downloads do it: the machine's proxy, no login."""
    t0 = time.monotonic()
    try:
        data, _final, _ctype = C.http_get(url, timeout, max_bytes)
        return data.decode('utf-8', 'replace'), {'ok': True, 'bytes': len(data), 'ms': int((time.monotonic() - t0) * 1000)}
    except Exception as e:  # noqa: BLE001
        return None, {'ok': False, 'error': C.scrub(f'{type(e).__name__}: {e}')[:160], 'ms': int((time.monotonic() - t0) * 1000)}


def refresh(cfg, left=None, force=False, script_always=False):
    """Ask YouTube which player is current and keep its pin. Two requests without a login; the second one (the script,
    2.6 MB) only for a player this machine does not know yet, or when script_always is set (doctor.py full wants to
    know whether the script can be downloaded at all).
    → {'ok', 'pin', 'changed', 'iframe_api': {...}, 'player_script': {...}}, or {'ok': False, 'skipped': why} when
    the last refresh is less than retry_s ago and force is not set."""
    s, st, now = settings(cfg), _state(), time.time()
    if not force and now - float(st.get('tried') or 0) < float(s['retry_s']):
        return {'ok': False, 'skipped': 'asked a short while ago'}
    t_end = time.monotonic() + (float(left) if left is not None else 2 * float(s['timeout_s']))
    st['tried'] = now
    C.write_json(_path(), st)
    base, out = str(s['base_url']).rstrip('/'), {'ok': False}

    def budget():
        return max(2.0, min(float(s['timeout_s']), t_end - time.monotonic()))

    text, row = _fetch(base + '/iframe_api', budget(), 300_000)
    m = _ID.search(text or '')
    pid = m.group(1).lower() if m else None
    if row['ok'] and not pid:
        row = {**row, 'ok': False, 'error': 'the page names no player'}
    out['iframe_api'] = {**row, 'player': pid} if pid else row
    if not pid:
        return out
    known = str(st.get('pin') or '')
    if known.endswith('@' + pid) and _PIN.fullmatch(known) and not script_always:
        st['at'] = now                               # still the current one
        C.write_json(_path(), st)
        out.update(ok=True, pin=known, changed=False)
        return out
    text, row = _fetch(f"{base}/s/player/{pid}/{str(s['script_path']).lstrip('/')}", budget(), 12_000_000)
    m = _STS.search(text or '')
    if row['ok'] and not m:
        row = {**row, 'ok': False, 'error': 'no signature timestamp in the script'}
    out['player_script'] = {**row, 'sts': m.group(1)} if m else row
    if m:
        new = f'{m.group(1)}@{pid}'
        st.update(pin=new, at=now)
        C.write_json(_path(), st)
        out.update(ok=True, pin=new, changed=new != known)
    return out


def summary(cfg):
    """For doctor.py and reports. A pin is no secret: it names a file YouTube serves to everyone."""
    got = current(cfg)
    if not got:
        return {'pin': None}
    return {'pin': got['pin'], 'source': got['source'],
            'age_days': round(max(0.0, time.time() - got['at']) / 86400, 1) if got['at'] else None}
