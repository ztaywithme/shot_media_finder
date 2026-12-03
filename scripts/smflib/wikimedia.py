"""Requests to Wikimedia's servers (Commons, Wikipedia), made the way its robot policy asks.

The policy (https://wikitech.wikimedia.org/wiki/Robot_policy and the Foundation's User-Agent policy) wants a script to

  * name itself and how its operator is reached, and never to copy a browser's User-Agent,
  * keep to two requests at a time to the media hosts,
  * wait as long as a "too many requests" answer (HTTP 429) says in Retry-After,
  * ask for originals or for one of the sizes Wikimedia renders anyway, and prefer those sizes to originals.

Why this file exists: the skill sent its browser-like User-Agent to every host. Wikimedia's thumbnail host answered
each such request with HTTP 429 ("we suspect this request is automated"): in a real shot all 29 pictures of the
archive engines were lost at the thumbnail step. Asked by name, the same addresses were answered at once.

Every request of the skill to these hosts comes through here: common.http_get() hands them to get(), and yt-dlp is
started inside visit() with the same name (ytdlp.call). The name goes to Wikimedia's hosts and to no other; a
redirect that leaves them is asked anew with the skill's ordinary headers (common.Crossing).

Without a contact (wikimedia.contact) nothing is asked of Wikimedia at all.
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse

from . import common as C

HOSTS = ('wikimedia.org', 'wikipedia.org')           # when the config cannot be read
WIDTHS = (20, 40, 60, 120, 250, 330, 500, 960, 1280, 1920, 3840)
MEDIA_HOSTS = ('upload.wikimedia.org', 'thumb.wikimedia.org')
NO_CONTACT = 'Wikimedia is not asked: no contact is set (wikimedia.contact)'
OFF_HERE = "Wikimedia's servers are not asked here (SMF_NO_WIKIMEDIA is set)"
SLOT_MAX_AGE_S = 900                                 # no request and no yt-dlp call takes that long

# /wikipedia/commons/7/76/Name.jpg  and  /wikipedia/commons/thumb/7/76/Name.jpg/330px-Name.jpg
_PATH = re.compile(r'^/([a-z]+)/([a-z0-9-]+)/(thumb/)?([0-9a-f])/([0-9a-f]{2})/([^/]+)(?:/([^/]+))?/?$')
_SIZED = re.compile(r'^((?:[a-z0-9]+-)*?)(\d+)px-(.+)$')
SAME_NAME = ('.jpg', '.jpeg', '.png', '.gif', '.webp')      # a rendition of these keeps the file's name
AS_JPEG = ('.tif', '.tiff')                                 # … of these gets ".jpg" added


class Refused(Exception):
    """Wikimedia is not asked now: no contact is set, it asked for a pause, or two requests are at work already."""


def settings(cfg=None):
    try:
        return (cfg or C.config()).get('wikimedia') or {}
    except Exception:  # noqa: BLE001
        return {}


def _split(url):
    url = str(url or '')
    return urllib.parse.urlsplit(url if '://' in url else 'https:' + url)


def ours(url, cfg=None):
    """Is this an address on Wikimedia's servers? `wikimedia.hosts` names them: a name covers the hosts under it; a
    name with a port ("127.0.0.1:8123") is that one server, which is how the tests stand in for Wikimedia."""
    try:
        u = _split(url)
    except ValueError:
        return False
    host, netloc = (u.hostname or '').lower(), (u.netloc or '').lower().rsplit('@', 1)[-1]
    for name in settings(cfg).get('hosts') or HOSTS:
        name = str(name).strip().lower().strip('.')
        if name and (host == name or host.endswith('.' + name) or netloc == name):
            return True
    return False


def version():
    try:
        return (C.state_dir() / 'installed_commit').read_text(encoding='utf-8').strip()[:7] or 'dev'
    except OSError:
        return 'dev'


def agent(cfg=None):
    """The User-Agent sent to Wikimedia: "<name>/<installed commit> (<contact>) python-urllib/<version>", the form its
    policy gives. → None when no contact is set: nothing is asked then."""
    w = settings(cfg)
    contact = re.sub(r'[\x00-\x1f\x7f()]+', ' ', str(w.get('contact') or '')).strip()
    if not contact:
        return None
    name = re.sub(r'[^A-Za-z0-9._-]+', '-', str(w.get('agent') or 'media-finder-bot')).strip('-') or 'media-finder-bot'
    return f'{name}/{version()} ({contact}) python-urllib/{sys.version_info.major}.{sys.version_info.minor}'


def state_word(cfg=None):
    return 'named' if agent(cfg) else 'no contact: not asked'


# ------------------------------------------------------------------ a pause Wikimedia asked for
def _dir():
    d = C.state_dir() / 'wikimedia'
    d.mkdir(parents=True, exist_ok=True)
    return d


def paused():
    """Seconds left of the pause Wikimedia asked for (HTTP 429, Retry-After); 0 when there is none."""
    left = float((C.read_json(_dir() / 'pause.json') or {}).get('until') or 0) - time.time()
    return left if left > 0 else 0.0


def note_refusal(retry_after=None, cfg=None):
    """Wikimedia answered 429. Nothing of this machine asks it again before the delay it named is over.
    → the seconds of that delay."""
    w = settings(cfg)
    try:
        delay = float(retry_after)
    except (TypeError, ValueError):
        delay = float(w.get('pause_s', 60))          # no delay named (or a date): the config's
    delay = min(3600.0, max(1.0, delay))
    until = time.time() + delay
    if until > float((C.read_json(_dir() / 'pause.json') or {}).get('until') or 0):
        C.write_json(_dir() / 'pause.json', {'until': until, 'retry_after_s': round(delay, 1), 't': time.time()})
    return delay


def forget():
    """Drop the pause (a test, or doctor.py after a change of the contact)."""
    (_dir() / 'pause.json').unlink(missing_ok=True)


# ------------------------------------------------------------------ two requests at a time, on the whole machine
def _take(n, deadline):
    """One of the machine's `n` places for a request to Wikimedia → its lock file, or None when none came free before
    `deadline` (time.monotonic()). A place whose process is gone, or older than any request, is nobody's."""
    d = _dir()
    while True:
        for i in range(max(1, int(n))):
            p = d / f'slot{i}.lock'
            try:
                fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    held = C.read_json(p) or {}
                    age = time.time() - p.stat().st_mtime
                    if age > SLOT_MAX_AGE_S or (held and not C.pid_alive(held.get('pid'))) or (not held and age > 3):
                        p.unlink(missing_ok=True)
                except OSError:
                    pass
                continue
            except OSError:
                continue
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump({'pid': os.getpid(), 't': time.time()}, f)
            return p
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.05)


def _give(p):
    try:
        p.unlink(missing_ok=True)
    except OSError:
        pass


def admit(url, cfg=None, patience=0.0):
    """May `url` be asked now? → the User-Agent to send. Raises Refused when not. A pause Wikimedia asked for is
    waited out here when no more than `patience` seconds (and wikimedia.wait_max_s) are left of it."""
    ua = agent(cfg)
    if not ua:
        raise Refused(NO_CONTACT)
    if os.environ.get('SMF_NO_WIKIMEDIA') and (_split(url).hostname or '') not in ('127.0.0.1', 'localhost'):
        raise Refused(OFF_HERE)                      # the tests: only their own stand-in servers are asked
    left = paused()
    if left > 0:
        if left > min(max(0.0, float(patience or 0)), float(settings(cfg).get('wait_max_s', 10))):
            raise Refused(f'Wikimedia asked for a pause: {math.ceil(left)} s of it are left')
        time.sleep(left + 0.05)
    return ua


@contextlib.contextmanager
def visit(url, cfg=None, patience=0.0, wait=10.0):
    """Something that asks Wikimedia for as long as the block lasts (a yt-dlp call): → the User-Agent it must send.
    It holds one of the machine's places meanwhile. Raises Refused before the block when Wikimedia is not to be asked."""
    ua = admit(url, cfg, patience)
    slot = _take(settings(cfg).get('at_once', 2), time.monotonic() + max(0.5, float(wait)))
    if slot is None:
        raise Refused('Wikimedia: the requests this machine may make at one time are all at work')
    try:
        yield ua
    finally:
        _give(slot)


def get(url, timeout=15, max_bytes=5_000_000, headers=None, patience=0.0, cfg=None):
    """common.http_get() for an address on Wikimedia's servers → (bytes, final_url, content_type).
    Sent by name, with no Referer and no cookie; a size Wikimedia does not render is replaced by one it does (tidy).
    A 429 is noted for the whole machine (note_refusal) and raised as it came."""
    cfg = cfg or C.config()
    url = tidy(url, cfg)
    ua = admit(url, cfg, patience)
    t_end = time.monotonic() + max(1.0, float(timeout))
    slot = _take(settings(cfg).get('at_once', 2), t_end - 2)
    if slot is None:
        raise Refused('Wikimedia: the requests this machine may make at one time are all at work')
    try:
        h = {k: v for k, v in (headers or {}).items() if k.lower() in ('accept', 'range')}
        h = {'Accept': '*/*', **h, 'User-Agent': ua}
        if (_split(url).hostname or '').lower() not in MEDIA_HOSTS:
            h['Accept-Encoding'] = 'gzip'            # pages and API answers; media files are compressed already
        try:
            return C.fetch(url, max(1.0, t_end - time.monotonic()), max_bytes, h)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                note_refusal(e.headers.get('Retry-After'), cfg)
            raise
    finally:
        _give(slot)


# ------------------------------------------------------------------ addresses: originals and rendered sizes
def parts(url):
    """A media address of Wikimedia taken apart → {'base', 'family', 'project', 'a', 'ab', 'name', 'prefix', 'width',
    'tail'}; width is None for an original. None when it is no such address (an archived or transcoded file, a page)."""
    try:
        u = _split(url)
    except ValueError:
        return None
    m = _PATH.match(u.path)
    if not m:
        return None
    family, project, thumb, a, ab, name, last = m.groups()
    out = {'base': f'{u.scheme}://{u.netloc}', 'family': family, 'project': project, 'a': a, 'ab': ab, 'name': name,
           'prefix': '', 'width': None, 'tail': None}
    if bool(thumb) != bool(last):
        return None
    if thumb:
        s = _SIZED.match(last)
        if not s:
            return None
        out.update(prefix=s.group(1), width=int(s.group(2)), tail=s.group(3))
    return out


def original(url):
    """The address of the original a rendition was made from (an original's own address stays)."""
    p = parts(url)
    if not p or p['width'] is None:
        return url
    base = p['base'].replace('//thumb.wikimedia.org', '//upload.wikimedia.org')     # originals live on the upload host
    return f"{base}/{p['family']}/{p['project']}/{p['a']}/{p['ab']}/{p['name']}"


def rendition(url, width):
    """The address of the same picture `width` pixels wide → None when it cannot be told (no media address, or a
    kind of file whose renditions are named by more than a width: SVG, PDF, video)."""
    p = parts(url)
    if not p:
        return None
    if p['width'] is not None:                       # a rendition already: the same name with the other width
        return (f"{p['base']}/{p['family']}/{p['project']}/thumb/{p['a']}/{p['ab']}/{p['name']}/"
                f"{p['prefix']}{int(width)}px-{p['tail']}")
    low = urllib.parse.unquote(p['name']).lower()
    if not low.endswith(SAME_NAME + AS_JPEG):
        return None
    # MediaWiki shortens the rendition's name when the file's name is longer than 160 bytes
    tail = p['name'] if len(urllib.parse.unquote_to_bytes(p['name'])) <= 160 else 'thumbnail.' + low.rsplit('.', 1)[-1]
    if low.endswith(AS_JPEG):
        tail += '.jpg'
    return f"{p['base']}/{p['family']}/{p['project']}/thumb/{p['a']}/{p['ab']}/{p['name']}/{int(width)}px-{tail}"


def widths(cfg=None):
    return sorted(int(x) for x in settings(cfg).get('widths') or WIDTHS)


def tidy(url, cfg=None):
    """A rendition in a size Wikimedia does not render by itself → the next smaller size it does (one that surely
    exists: the original is at least as wide as the size that was named). Anything else stays."""
    p = parts(url)
    if not p or p['width'] is None:
        return url
    std = widths(cfg)
    if p['width'] in std:
        return url
    return rendition(url, max([x for x in std if x <= p['width']] or std[:1]))


def thumb_address(url, cfg=None):
    """What image_thumbs.py asks for in place of `url`: the thumbnail size (wikimedia.thumb_width) of an original,
    never the original itself where a rendition can be named."""
    p = parts(url)
    if p and p['width'] is None:
        return rendition(url, int(settings(cfg).get('thumb_width', 330))) or url
    return tidy(url, cfg)


def full_addresses(c, cfg=None):
    """The addresses image_full.py tries for a candidate whose picture is on Wikimedia, best first
    → [(address, where from)]. An original wider than wikimedia.full_width is taken at that width (the policy prefers
    rendered sizes to originals, and such an original is tens of megabytes); otherwise the original, and a rendered
    size only when the original cannot be had (too large, or a format Pillow cannot read)."""
    src = str(c.get('img_src') or '')
    orig = original(src)
    if not parts(orig):
        return [(tidy(src, cfg), 'img_src')]
    full = int(settings(cfg).get('full_width', 3840))
    w = int(c.get('declared_w') or 0)
    smaller = [x for x in sorted(widths(cfg), reverse=True) if x <= full and x >= 1280 and (not w or x <= w)]
    sized = [(rendition(orig, x), f'wikimedia {x}px') for x in smaller if rendition(orig, x)]
    if w > full and sized:
        return sized[:2]
    return [(orig, 'img_src')] + sized[:2 if not w else 1]


# ------------------------------------------------------------------ doctor.py
def doctor(cfg=None):
    """One thumbnail asked of Wikimedia by name: is this machine answered? (doctor.py full)"""
    cfg = cfg or C.config()
    w = settings(cfg)
    ua = agent(cfg)
    out = {'named': bool(ua), 'at_once': int(w.get('at_once', 2))}
    if not ua:
        out['note'] = NO_CONTACT
        return out
    out['agent'] = ua.split(' (')[0]                 # the name and version; the contact is not repeated in reports
    url = str(w.get('probe') or '')
    if not url:
        return out
    left = paused()
    if left > 0:
        out.update(ok=False, error='paused', pause_left_s=math.ceil(left))
        return out
    t0 = time.monotonic()
    try:
        data, _u, ctype = C.http_get(url, timeout=15, max_bytes=2_000_000)
        out.update(ok=len(data) > 500 and ctype.startswith('image/'), bytes=len(data), content_type=ctype.split(';')[0])
    except Refused as e:
        out.update(ok=None, note=str(e))
    except urllib.error.HTTPError as e:
        out.update(ok=False, error=f'HTTP {e.code}')
        if e.headers.get('Retry-After'):
            out['retry_after'] = str(e.headers.get('Retry-After'))[:20]
    except Exception as e:  # noqa: BLE001
        out.update(ok=False, error=f'{type(e).__name__}: {e}'[:160])
    out['seconds'] = round(time.monotonic() - t0, 1)
    return out
