"""Stock footage from Pexels, for the shots whose plan allows `stock_video`.

YouTube has little for a plain B-roll line: a shot wanting a car driving away down a quiet road at dusk read 13
videos there and ended with nothing (views from inside the car, music loops, a game render). Pexels' video search has
real footage of that kind, in landscape, with direct file links.

The keys are the lines of <state>/pexels_key.txt (or the environment variable PEXELS_API_KEY): one key a line, the
first one that the service accepts is used. A key is sent as a header and never stands in a URL, an error text or an
output. A rate limit is not answered by trying the next key: the service is left alone for a while
(<state>/pexels_block.json).

Every clip the search keeps gets its metadata written where ytdlp.info() looks first (smflib/stock.py), with the
links of its renditions. The later steps read frames and cut the clip from those files; yt-dlp is not involved.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse

from . import common as C
from . import searx
from . import stock

ENGINE = 'pexels'
HOST = 'pexels.com'
AGENT = 'stock-footage-search-script'       # says what asks; names no project, person or machine
DEFAULTS = {'enabled': True, 'url': 'https://api.pexels.com', 'sources': ['stock_video'], 'rounds': [], 'queries': 2,
            'per_page': 24, 'orientation': 'landscape', 'size': 'medium', 'min_height': 720, 'max_duration_s': 180,
            'timeout_s': 12, 'cooldown_s': 3600, 'retry_s': 300, 'doctor_query': 'city street at night'}


class Failure(Exception):
    """kind: no_key | bad_key | rate_limit | unreachable | http_NNN | error. detail: the service's own words."""

    def __init__(self, kind, detail=''):
        super().__init__(kind)
        self.kind, self.detail = kind, detail


def settings(cfg):
    return C.deep_merge(DEFAULTS, (((cfg or {}).get('video') or {}).get('stock') or {}).get('pexels') or {})


def keys():
    """The keys of this machine, in the order they are written: one a line; a line starting with # is a comment."""
    text = os.environ.get('PEXELS_API_KEY') or ''
    if not text.strip():
        p = C.state_dir() / 'pexels_key.txt'
        text = p.read_text(encoding='utf-8', errors='replace') if p.exists() else ''
    out = []
    for line in text.splitlines():
        found = [] if line.lstrip().startswith('#') else re.findall(r'[A-Za-z0-9]{30,}', line)
        if found and found[0] not in out:
            out.append(found[0])
    return out


def wanted(shot, cfg, rnd):
    """Is Pexels asked in this round of this shot? Only when the plan allows stock footage for the shot."""
    bc = settings(cfg)
    rounds = [int(x) for x in bc.get('rounds') or []]
    return bool(bc.get('enabled', True) and set(shot.get('allowed_sources') or []) & set(bc.get('sources') or [])
                and (not rounds or int(rnd) in rounds))


def _clean(text, k):
    text = str(text or '')
    return C.scrub(text.replace(k, '***') if k else text)[:200]


def block_file():
    return C.state_dir() / 'pexels_block.json'


def paused():
    """→ (kind, minutes left) while the service is not to be asked, else None."""
    b = C.read_json(block_file()) or {}
    left = float(b.get('until') or 0) - time.time()
    return (str(b.get('why') or 'error'), max(1, round(left / 60))) if left > 0 else None


def pause(kind, detail, seconds):
    C.write_json(block_file(), {'until': time.time() + float(seconds), 'why': kind, 'detail': detail, 'noted': time.time()})


def _get(base, path, params, timeout, k):
    """One request with one key → the decoded JSON. Raises Failure."""
    url = base.rstrip('/') + '/' + path + '?' + urllib.parse.urlencode(params)
    try:
        data, _u, _ct = C.http_get(url, timeout=timeout, max_bytes=6_000_000,
                                   headers={'Authorization': k, 'Accept': 'application/json', 'User-Agent': AGENT})
    except urllib.error.HTTPError as e:
        try:
            said = e.read(2000).decode('utf-8', 'replace')
            said = str((json.loads(said) or {}).get('error') or '') if said.lstrip().startswith('{') else ''
        except Exception:  # noqa: BLE001
            said = ''
        kind = 'bad_key' if e.code in (401, 403) else 'rate_limit' if e.code == 429 else f'http_{e.code}'
        raise Failure(kind, _clean(said, k)) from None
    except Exception as e:  # noqa: BLE001
        raise Failure('unreachable', type(e).__name__) from None
    try:
        out = json.loads(data.decode('utf-8', 'replace'))
    except ValueError:
        raise Failure('error', 'the answer is not JSON') from None
    if not isinstance(out, dict):
        raise Failure('error', 'the answer is not an object')
    return out


def ask(base, path, params, timeout):
    """The request with the first key the service accepts. A refused key is passed over; a rate limit is not."""
    ks = keys()
    if not ks:
        raise Failure('no_key')
    last = None
    for k in ks:
        try:
            return _get(base, path, params, timeout, k)
        except Failure as e:
            if e.kind != 'bad_key':
                raise
            last = e
    raise last


def title_of(page, vid):
    """Pexels gives a clip no title of its own; its page address carries one ("…/video/car-on-road-13211307/")."""
    slug = urllib.parse.urlsplit(page).path.rstrip('/').rsplit('/', 1)[-1]
    words = re.sub(r'-?\d+$', '', slug).replace('-', ' ').strip()
    return (words[:1].upper() + words[1:]) if words else f'Pexels video {vid}'


def rows(data, bc=None):
    """A Pexels answer → results shaped like SearXNG ones (engine `pexels`). Each row carries `_info`: the clip's
    metadata in the form yt-dlp gives, with the links of its mp4 renditions in `direct_files`. Left out: upright
    clips, clips longer than max_duration_s, and clips whose best rendition is below min_height."""
    bc = bc or DEFAULTS
    out = []
    for v in data.get('videos') or []:
        page, vid = str(v.get('url') or ''), v.get('id')
        if not page.startswith('http') or not vid:
            continue
        w, h, dur = int(v.get('width') or 0), int(v.get('height') or 0), float(v.get('duration') or 0)
        if not dur or dur > float(bc['max_duration_s']) or (w and h and w < h):
            continue
        files = [{'url': str(f['link']), 'height': int(f['height']), 'width': int(f['width']), 'fps': f.get('fps'),
                  'size': int(f.get('size') or 0)}
                 for f in v.get('video_files') or []
                 if str(f.get('file_type') or '') == 'video/mp4' and str(f.get('link') or '').startswith('http')
                 and f.get('height') and f.get('width')]
        if not files or max(f['height'] for f in files) < int(bc['min_height']):
            continue
        user = v.get('user') or {}
        title, name = title_of(page, vid), str(user.get('name') or '').strip()
        info = {'id': str(vid), 'extractor': ENGINE, 'stock': ENGINE, 'title': title, 'duration': dur, 'uploader': name,
                'uploader_url': user.get('url'), 'webpage_url': page, 'width': w or None, 'height': h or None,
                'thumbnail': v.get('image'), 'tags': [str(t) for t in v.get('tags') or []][:12],
                'description': 'Stock footage from Pexels, free to use under the Pexels licence.'
                               + (f' Videographer: {name}.' if name else ''),
                'formats': [{'format_id': f"mp4-{f['height']}", 'url': f['url'], 'ext': 'mp4', 'vcodec': 'h264',
                             'acodec': 'none', 'height': f['height'], 'width': f['width'], 'fps': f['fps'],
                             'filesize': f['size'] or None, 'protocol': 'https'} for f in files],
                'direct_files': files}
        out.append({'engine': ENGINE, 'engines': [ENGINE], 'url': page, 'title': title, 'author': name, 'length': dur,
                    'thumbnail': v.get('image'), 'content': f'{w}x{h} · stock footage on Pexels', '_info': info})
    return out


def search(q, cfg, timeout, cache=True):
    """One query → (rows, from cache: bool). Raises Failure."""
    bc = settings(cfg)
    params = {'query': q, 'per_page': int(bc['per_page'])}
    for name in ('orientation', 'size'):
        if bc.get(name):
            params[name] = str(bc[name])
    h = hashlib.sha1(json.dumps(['pexels1', sorted(params.items()), bc['max_duration_s'], bc['min_height']]).encode()).hexdigest()[:20]
    path = C.cache_dir('search') / f'pexels_{h}.json'
    hit = C.read_json(path) if cache else None
    if hit and time.time() - float(hit.get('t') or 0) < float(cfg['searxng']['cache_ttl_s']):
        return hit['rows'], True
    found = rows(ask(bc['url'], 'videos/search', params, timeout), bc)
    C.write_json(path, {'t': time.time(), 'q': q, 'rows': found})
    return found, False


def find(queries, cfg, left):
    """The round's queries, sent to Pexels' video search → ([(query, rows)], what happened).
    `left()` → seconds the step still has."""
    bc = settings(cfg)
    info = {'source': ENGINE, 'used': False}
    if not keys():
        return [], dict(info, reason='no_key')
    held = paused()
    if held:
        return [], dict(info, reason=held[0], paused_min=held[1])
    todo = [q for q in queries if q][:max(1, int(bc['queries']))]

    def time_for_one():
        return min(float(bc['timeout_s']), float(left()) - 2)

    if not todo or time_for_one() < 4:
        return [], dict(info, reason='no_time' if todo else 'no_queries')

    def one(q):
        """→ (query, rows, from cache, Failure or None, sent again: bool). A request that got no answer is sent once
        more when the step has the time: on a Muse machine the first request to Pexels ran into its timeout, and the
        two sent a minute later were answered at once."""
        again = False
        while True:
            try:
                found, cached = search(q, cfg, time_for_one())
                return q, found, cached, None, again
            except Failure as e:
                if e.kind != 'unreachable' or again or time_for_one() < 4:
                    return q, [], False, e, again
                again = True

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(todo)) as ex:
        answers = list(ex.map(one, todo))
    fails = [a[3] for a in answers if a[3]]
    good = [a[:3] for a in answers if not a[3]]
    retried = sum(1 for a in answers if a[4])
    if fails:
        refused = [e for e in fails if e.kind in ('rate_limit', 'bad_key')]
        e = (refused or fails)[0]
        info.update(reason=e.kind, detail=e.detail or None)
        # A refusal pauses the service for long. Any other failure pauses it for a short while, and only when no
        # query of this round got through: a service that answered the query next to it is there.
        if refused or not good:
            wait = float(bc['cooldown_s'] if refused else bc['retry_s'])
            pause(e.kind, e.detail, wait)
            info['paused_min'] = max(1, round(wait / 60))
    info['retried'] = retried or None
    if not good:
        return [], {a: b for a, b in info.items() if b is not None}
    info.update(used=True, searches=sum(1 for _q, _r, c in good if not c) + len(fails) + retried,
                cached=sum(1 for _q, _r, c in good if c) or None, results=sum(len(r) for _q, r, _c in good))
    return [(q, r) for q, r, _c in good], {a: b for a, b in info.items() if b is not None}


def remember(kept, found):
    """The clips of this round that became candidates: their metadata goes where the next steps read it.
    `kept`: candidates of searx.process(); `found`: [(query, rows)] of find(). → the keys of those candidates."""
    infos = {r['url']: r['_info'] for _q, rs in found for r in rs if r.get('_info')}
    known = set()
    for c in kept:
        info = infos.get(c.get('page_url'))
        if info and c.get('host') == HOST:
            stock.remember(c['key'], info)
            known.add(c['key'])
    return known


def state_word(cfg):
    """One word for doctor.py preflight; reads only files."""
    if not settings(cfg).get('enabled', True):
        return 'off'
    n = len(keys())
    if not n:
        return 'no key'
    held = paused()
    return f'paused ({held[0]}), {held[1]} min left' if held else f"ready ({n} key{'s' if n > 1 else ''})"


def doctor(cfg, query=None):
    """Can this machine use Pexels? One live search, then the first bytes of one clip file (the files come from
    another host than the search). A search that works ends a pause.

    One request without an answer is no verdict: it is sent a second time, as find() does. (On a Muse machine the
    probe's only request timed out and the report said the search does not work; the shot run right after it got
    its clip from Pexels.) `first_try` tells of a first request that failed before the second was answered."""
    bc = settings(cfg)
    out = {'enabled': bool(bc.get('enabled', True)), 'keys': len(keys())}
    if not out['enabled'] or not out['keys']:
        return out
    q = query or bc['doctor_query']
    found, failed, took = None, [], 0.0
    for _try in (1, 2):
        t0 = time.monotonic()
        try:
            found, _cached = search(q, cfg, float(bc['timeout_s']), cache=False)
            took = round(time.monotonic() - t0, 1)
            break
        except Failure as e:
            failed.append({'error': e.kind, 'detail': e.detail or None, 'seconds': round(time.monotonic() - t0, 1)})
            if e.kind != 'unreachable':
                break
    if found is None:
        out.update(ok=False, error=failed[-1]['error'], detail=failed[-1]['detail'], tries=len(failed),
                   seconds=[f['seconds'] for f in failed])
        return out
    out.update(ok=True, query=q, results=len(found), seconds=took, first=(found[0]['title'][:70] if found else None))
    if failed:
        out['first_try'] = {a: b for a, b in failed[0].items() if b is not None}
    block_file().unlink(missing_ok=True)
    if found:
        small = stock.pick(found[0]['_info']['direct_files'], 240)
        try:
            t0 = time.monotonic()
            data, _u, ctype = C.http_get(small['url'], timeout=15, max_bytes=70_000, headers={'Range': 'bytes=0-65535'})
            out['file'] = {'ok': True, 'host': searx.host_of(small['url']), 'bytes': len(data), 'type': ctype,
                           'seconds': round(time.monotonic() - t0, 1)}
        except Exception as e:  # noqa: BLE001
            out['file'] = {'ok': False, 'host': searx.host_of(small['url']), 'error': f'{type(e).__name__}: {C.scrub(str(e))[:100]}'}
    return out
