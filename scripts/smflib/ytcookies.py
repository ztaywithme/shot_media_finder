"""YouTube account cookies for yt-dlp, used in turn.

The pool is every Netscape cookie file <state>/youtube_cookies/*.txt, one account per file; <state>/cookies.txt counts
as one more. A file whose name ends in -error is never used.

* When: only after YouTube refused the machine without a login (ytdlp.call asks the player clients first). Once a
  cookie was answered, cookies are asked first for ytdlp.cookies.prefer_s; after that the call without a login is
  tried again. Fewer calls carry a login that way, and an account is all a datacenter IP can lose.
* Each call gets the next usable cookie (round-robin) as a private copy: yt-dlp writes the jar back when it ends, and
  the file the user put there stays as it is.
* A cookie is BROKEN when the file is no Netscape cookie file, holds no YouTube login (LOGIN_INFO and a SAPISID
  cookie) or the login has expired, or when yt-dlp says the account cookies are no longer valid or the account is
  closed. The file is renamed <name>-error, the reason goes to youtube_cookies/_errors.log, and the same call takes
  the next cookie. The user replaces the file; a new *.txt is picked up by itself.
* The bot check / HTTP 429 while a cookie is used is the IP's doing, not the account's: the cookie rests for
  ytdlp.cookies.rest_s and is not renamed. No other account is spent on that call.

No value of a cookie is ever logged or printed. Outputs name a cookie by its place in the pool ("cookie 2"), never by
its file name. The rules follow crew_v2's scripts/visual_stock/yt_cookies.py, which uses its cookies on every call.
"""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import time

from . import common as C

# player_client: with a login yt-dlp adds web_embedded to its own clients; that one needs the video's embed page, and
# when the page cannot be fetched (a Muse machine, 2026-12-02) yt-dlp 2026.11.23 dies on it and takes the whole call
# down, the clients that could have answered included. So the call with a login asks yt-dlp's clients without it.
DEFAULTS = {'enabled': True, 'tries': 3, 'rest_s': 1800, 'prefer_s': 1800, 'player_client': 'default,-web_embedded',
            'through_proxy': False}        # an account stays on the machine's own address: one IP per account
ERR_SUFFIX = '-error'
_INVALID = re.compile(r'account cookies are no longer valid|cookies? (have|has) (likely )?been rotated', re.I)
_DEAD = re.compile(r'account (has been|was) (terminated|suspended|disabled)|this account has been terminated', re.I)
_LOAD = re.compile(r'failed to load cookies|cookies file must be netscape|invalid length|invalid expires at|'
                   r'does not look like a netscape|cookieloaderror', re.I)
_NOFMT = re.compile(r'no video formats found|n challenge solving failed|requested format is not available', re.I)
_SAPISID = ('SAPISID', '__Secure-1PAPISID', '__Secure-3PAPISID')
_seq = [0]


def settings(cfg):
    return C.deep_merge(DEFAULTS, (cfg.get('ytdlp') or {}).get('cookies') or {})


def folder():
    return C.state_dir() / 'youtube_cookies'


def pool():
    """The cookie files in use, in a fixed order."""
    d = folder()
    files = sorted(p for p in d.iterdir() if p.is_file() and p.name.endswith('.txt') and ':' not in p.name) if d.is_dir() else []
    single = C.state_dir() / 'cookies.txt'
    return files + ([single] if single.is_file() else [])


def _key(p):
    p = pathlib.Path(p)
    return p.name if p.parent.name == 'youtube_cookies' else '../' + p.name


def _state():
    return C.read_json(C.state_dir() / 'yt_cookies.json') or {}


def _save(st):
    C.write_json(C.state_dir() / 'yt_cookies.json', st)


def _mtime(p):
    try:
        return pathlib.Path(p).stat().st_mtime
    except OSError:
        return None


def login_problem(path):
    """→ None when the file holds a live YouTube login, else a short reason (format, login, expiry)."""
    try:
        text = pathlib.Path(path).read_text(encoding='utf-8', errors='replace')
    except OSError as e:
        return f'unreadable: {type(e).__name__}'
    rows = []
    for ln in text.splitlines():
        if ln.startswith('#HttpOnly_'):
            ln = ln[len('#HttpOnly_'):]
        elif not ln.strip() or ln.startswith('#'):
            continue
        f = ln.split('\t')
        if len(f) < 7:
            return 'not a Netscape cookie file'
        rows.append(f)
    if not rows:
        return 'empty cookie file'
    yt = {f[5]: f for f in rows if 'youtube.com' in f[0]}
    if 'LOGIN_INFO' not in yt or not any(k in yt for k in _SAPISID):
        return 'no YouTube login (LOGIN_INFO / SAPISID missing)'
    try:
        exp = int(yt['LOGIN_INFO'][4] or 0)
    except ValueError:
        exp = 0
    if exp and exp < time.time():
        return 'LOGIN_INFO expired'
    return None


def retire(path, why):
    """Rename <file> → <file>-error and log the reason (never a value of the cookie). Never raises."""
    path = pathlib.Path(path)
    why = re.sub(r'\s+', ' ', str(why or ''))[:160]
    try:
        path.rename(path.with_name(path.name + ERR_SUFFIX))
    except OSError:
        return
    try:
        folder().mkdir(parents=True, exist_ok=True)
        with open(folder() / '_errors.log', 'a', encoding='utf-8') as fh:
            fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}\t{path.name}\t{why}\n")
    except OSError:
        pass
    st = _state()
    for part in ('rest', 'ok'):
        (st.get(part) or {}).pop(_key(path), None)
    _save(st)


def rest(path, cfg):
    """The bot check answered while this cookie was used: leave it alone for a while."""
    st = _state()
    st.setdefault('rest', {})[_key(path)] = time.time() + float(settings(cfg)['rest_s'])
    st['first_until'] = 0
    _save(st)


def pick(cfg, exclude=()):
    """→ (file, its place in the pool counted from 1) of the next usable cookie, or None."""
    if not settings(cfg).get('enabled', True):
        return None
    files = pool()
    if not files:
        return None
    st, now = _state(), time.time()
    start = int(st.get('rr') or 0) % len(files)
    for p in files[start:] + files[:start]:
        if str(p) in exclude or float((st.get('rest') or {}).get(_key(p)) or 0) > now:
            continue
        mt = _mtime(p)
        if (st.get('ok') or {}).get(_key(p)) != mt:      # looked at once per version of the file
            why = login_problem(p)
            if why:
                retire(p, why)
                st = _state()
                continue
            st.setdefault('ok', {})[_key(p)] = mt
        st['rr'] = (files.index(p) + 1) % len(files)
        _save(st)
        return p, files.index(p) + 1
    return None


def lease(path):
    """A private copy for one yt-dlp run (yt-dlp rewrites the file it is given)."""
    _seq[0] += 1
    tmp = C.cache_dir('yt_cookies_tmp') / f'ck_{os.getpid()}_{_seq[0]}.txt'
    shutil.copyfile(path, tmp)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    return str(tmp)


def release(tmp):
    if tmp:
        pathlib.Path(tmp).unlink(missing_ok=True)


def preferred():
    """A cookie was answered a short while ago: cookies are asked first."""
    return float(_state().get('first_until') or 0) > time.time()


def note_works(cfg):
    st = _state()
    st['first_until'] = time.time() + float(settings(cfg)['prefer_s'])
    _save(st)


def forget():
    st = _state()
    if st.get('first_until'):
        st['first_until'] = 0
        _save(st)


def broken(text):
    """yt-dlp's output says the cookie itself is no good → a short reason, else None."""
    text = str(text or '')
    if _DEAD.search(text):
        return 'the account is closed'
    if _INVALID.search(text):
        return 'the account cookies are no longer valid'
    if _LOAD.search(text):
        return 'yt-dlp cannot load the cookie file'
    return None


def no_formats(text):
    """With a login YouTube serves clients whose formats need more than this machine gives: not the cookie's fault."""
    return bool(_NOFMT.search(str(text or '')))


def summary(cfg=None):
    """Counts only: for doctor.py and reports."""
    files, st, now = pool(), _state(), time.time()
    resting = sum(1 for p in files if float((st.get('rest') or {}).get(_key(p)) or 0) > now)
    d = folder()
    retired = (sum(1 for p in d.iterdir() if p.name.endswith('.txt' + ERR_SUFFIX)) if d.is_dir() else 0) \
        + (1 if (C.state_dir() / ('cookies.txt' + ERR_SUFFIX)).exists() else 0)
    return {'enabled': bool(settings(cfg or {}).get('enabled', True)), 'files': len(files), 'usable': len(files) - resting,
            'resting': resting, 'retired': retired, 'asked_first': preferred()}


def state_word(cfg):
    s = summary(cfg)
    if not s['enabled']:
        return 'off'
    if not s['files'] and not s['retired']:
        return 'none'
    return ', '.join(f'{s[k]} {k}' for k in ('usable', 'resting', 'retired') if s[k] or k == 'usable')
