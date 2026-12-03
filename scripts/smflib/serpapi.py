"""YouTube's own search through serpapi.com: the stand-in for SearXNG's `youtube` engine when that engine gives nothing.
A second stand-in, for `google videos`, asks Google's web results on YouTube the same way (kind `google`).

The key is one line in <state>/serpapi_key.txt (or the environment variable SERPAPI_API_KEY). SerpApi takes the key
only as a URL parameter (a header is refused), so no URL of this module ever reaches an error text or an output:
an error is a short word plus what the service itself said, with the key cut out.

One search is one paid request (the free plan has 250 a month). Answers are kept for searxng.cache_ttl_s like every
other query; an empty answer is kept too, it was paid for as well. After "out of searches" or a refused key the
service is not asked again for a while (<state>/serpapi_block.json).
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

ENGINE = 'serpapi'
DEFAULTS = {'enabled': True, 'for_engine': 'youtube', 'url': 'https://serpapi.com', 'queries': 2, 'timeout_s': 12,
            'cooldown_s': 21600, 'retry_s': 300, 'params': {'sp': 'EgIQAQ==', 'gl': 'us', 'hl': 'en'}}
# The second stand-in, for SearXNG's `google videos`: Google refuses SearXNG's requests (HTTP 403 since March 2026,
# a CAPTCHA on a Muse machine). It asks Google's web results for "<query> site:youtube.com". SerpApi's own
# `google_videos` engine is no use: 17 of 20 links it gave were Google redirect links (measured 2026-12-03), while
# 16 of 19 web results were direct YouTube links, with duration, channel and date.
ENGINE_GOOGLE = 'serpapi.google'
GOOGLE_DEFAULTS = {'enabled': True, 'for_engine': 'google videos', 'url': 'https://serpapi.com', 'queries': 2,
                   'rounds': [2], 'site': 'youtube.com', 'timeout_s': 12, 'cooldown_s': 21600, 'retry_s': 300,
                   'params': {'gl': 'us', 'hl': 'en'}}
NOTHING = "hasn't returned any results"          # the service's words for an empty answer (not a failure)
_WATCH = re.compile(r'^https?://(?:www\.|m\.)?(?:youtube\.com/watch\?(?:[^#]*&)?v=|youtu\.be/)[A-Za-z0-9_-]{11}')


class Failure(Exception):
    """kind: bad_key | quota | unreachable | http_NNN | error. detail: the service's own words, never a URL."""

    def __init__(self, kind, detail=''):
        super().__init__(kind)
        self.kind, self.detail = kind, detail


def settings(cfg, kind='youtube'):
    """The settings of a stand-in: `youtube` (video.youtube_backup) or `google` (video.google_backup)."""
    base, name = (GOOGLE_DEFAULTS, 'google_backup') if kind == 'google' else (DEFAULTS, 'youtube_backup')
    return C.deep_merge(base, (cfg.get('video') or {}).get(name) or {})


def key():
    k = (os.environ.get('SERPAPI_API_KEY') or '').strip()
    if not k:
        p = C.state_dir() / 'serpapi_key.txt'
        if p.exists():
            found = re.findall(r'[A-Za-z0-9_-]{20,}', p.read_text(encoding='utf-8', errors='replace'))
            k = found[0] if found else ''
    return k or None


def _clean(text, k):
    text = str(text or '')
    return C.scrub(text.replace(k, '***') if k else text)[:200]


def block_file():
    return C.state_dir() / 'serpapi_block.json'


def paused():
    """→ (kind, minutes left) while the service is not to be asked, else None."""
    b = C.read_json(block_file()) or {}
    left = float(b.get('until') or 0) - time.time()
    return (str(b.get('why') or 'error'), max(1, round(left / 60))) if left > 0 else None


def pause(kind, detail, seconds):
    C.write_json(block_file(), {'until': time.time() + float(seconds), 'why': kind, 'detail': detail, 'noted': time.time()})


def _get(base, path, params, timeout, k):
    """One request → the decoded JSON. Raises Failure; nothing of the URL is in it."""
    url = base.rstrip('/') + '/' + path + '?' + urllib.parse.urlencode(dict(params, api_key=k))
    try:
        data, _u, _ct = C.http_get(url, timeout=timeout, max_bytes=6_000_000, headers={'Accept': 'application/json'})
    except urllib.error.HTTPError as e:
        try:
            said = json.loads(e.read(4000).decode('utf-8', 'replace')).get('error')
        except Exception:  # noqa: BLE001
            said = ''
        kind = 'bad_key' if e.code == 401 else 'quota' if e.code == 429 else f'http_{e.code}'
        raise Failure(kind, _clean(said, k)) from None
    except Exception as e:  # noqa: BLE001
        raise Failure('unreachable', type(e).__name__) from None
    try:
        out = json.loads(data.decode('utf-8', 'replace'))
    except ValueError:
        raise Failure('error', 'the answer is not JSON') from None
    said = str(out.get('error') or '') if isinstance(out, dict) else 'the answer is not an object'
    if said and NOTHING not in said:
        low = said.lower()
        kind = 'bad_key' if 'api key' in low else 'quota' if 'run out of searches' in low or 'throughput' in low else 'error'
        raise Failure(kind, _clean(said, k))
    return out


def rows(data):
    """A SerpApi YouTube answer → results shaped like SearXNG ones (engine `serpapi`). Only its videos are taken:
    Shorts, playlists, channels and advertisements stand in blocks of their own."""
    out = []
    for v in data.get('video_results') or []:
        link = str(v.get('link') or '')
        if not link.startswith('http'):
            continue
        if any(str(x).strip().upper() == 'LIVE' for x in v.get('extensions') or []):
            continue                                 # a running broadcast has no length and no fixed frames
        ch, thumb = v.get('channel'), v.get('thumbnail')
        about = [str(v.get('published_date') or ''), f"{v['views']} views" if v.get('views') is not None else '',
                 str(v.get('description') or '')]
        out.append({'engine': ENGINE, 'engines': [ENGINE], 'url': link, 'title': str(v.get('title') or ''),
                    'author': str(ch.get('name') or '') if isinstance(ch, dict) else str(ch or ''),
                    'length': v.get('length'),
                    'thumbnail': (thumb.get('static') if isinstance(thumb, dict) else thumb) or None,
                    'content': ' · '.join(x for x in about if x)[:400]})
    return out


def google_rows(data):
    """A SerpApi answer of Google's web search for "<query> site:youtube.com" → results shaped like SearXNG ones
    (engine `serpapi.google`). Only links to a YouTube video are taken: channels, playlists, Shorts and the odd page
    of another site stay out. `source` reads "YouTube · <channel>"."""
    out = []
    for v in data.get('organic_results') or []:
        link = str(v.get('link') or '')
        if not _WATCH.match(link):
            continue
        source, thumb = str(v.get('source') or ''), str(v.get('thumbnail') or '')
        about = [str(v.get('date') or ''), str(v.get('snippet') or '')]
        out.append({'engine': ENGINE_GOOGLE, 'engines': [ENGINE_GOOGLE], 'url': link, 'title': str(v.get('title') or ''),
                    'author': source.split('·', 1)[1].strip() if '·' in source else '',
                    'length': v.get('duration'), 'thumbnail': thumb if thumb.startswith('http') else None,
                    'content': ' · '.join(x for x in about if x)[:400]})
    return out


def search(q, cfg, timeout, k=None, cache=True, kind='youtube'):
    """One query → (rows, from cache: bool). Raises Failure. `kind`: `youtube` (YouTube's own search) or `google`
    (Google's web results for the query on YouTube)."""
    bc = settings(cfg, kind)
    k = k or key()
    if not k:
        raise Failure('no_key')
    extra = {str(a): str(b) for a, b in (bc.get('params') or {}).items()}
    params = ({'engine': 'google', 'q': f"{q} site:{bc['site']}", **extra} if kind == 'google'
              else {'engine': 'youtube', 'search_query': q, **extra})
    h = hashlib.sha1(json.dumps(['serpapi1', sorted(params.items())]).encode()).hexdigest()[:20]
    path = C.cache_dir('search') / f'serpapi_{h}.json'
    hit = C.read_json(path) if cache else None
    if hit and time.time() - float(hit.get('t') or 0) < float(cfg['searxng']['cache_ttl_s']):
        return hit['rows'], True
    found = (google_rows if kind == 'google' else rows)(_get(bc['url'], 'search.json', params, timeout, k))
    C.write_json(path, {'t': time.time(), 'q': q, 'rows': found})
    return found, False


def backup(queries, cfg, left, why, kind='youtube'):
    """The round's queries, sent to YouTube's search (or, kind `google`, to Google's web results on YouTube) through
    SerpApi → ([(query, rows)], what happened).
    `left()` → seconds the step still has. `why`: what made the stand-in necessary (it is only passed on).
    The second value is None when the stand-in is switched off."""
    bc = settings(cfg, kind)
    if not bc.get('enabled', True):
        return [], None
    info = {'used': False, 'why': why}
    k = key()
    if not k:
        return [], dict(info, reason='no_key')
    held = paused()
    if held:
        return [], dict(info, reason=held[0], paused_min=held[1])
    todo = [q for q in queries if q][:max(1, int(bc['queries']))]
    t = min(float(bc['timeout_s']), float(left()) - 2)
    if not todo or t < 4:
        return [], dict(info, reason='no_time' if todo else 'no_queries')

    def one(q):
        try:
            found, cached = search(q, cfg, t, k, kind=kind)
            return q, found, cached, None
        except Failure as e:
            return q, [], False, e

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(todo)) as ex:
        answers = list(ex.map(one, todo))
    fails = [e for _q, _r, _c, e in answers if e]
    good = [(q, r, c) for q, r, c, e in answers if not e]
    if fails:
        e = fails[0]
        hourly = 'hour' in e.detail.lower() or 'throughput' in e.detail.lower()
        wait = (3600 if hourly else float(bc['cooldown_s'])) if e.kind in ('quota', 'bad_key') else float(bc['retry_s'])
        pause(e.kind, e.detail, wait)
        info.update(reason=e.kind, detail=e.detail or None, paused_min=max(1, round(wait / 60)))
    if not good:
        return [], {a: b for a, b in info.items() if b is not None}
    info.update(used=True, searches=sum(1 for _q, _r, c in good if not c) + len(fails),
                cached=sum(1 for _q, _r, c in good if c) or None, results=sum(len(r) for _q, r, _c in good))
    return [(q, r) for q, r, _c in good], {a: b for a, b in info.items() if b is not None}


def account(cfg, timeout=15, k=None):
    """What the account has left; this request is free. Raises Failure."""
    k = k or key()
    if not k:
        raise Failure('no_key')
    a = _get(settings(cfg)['url'], 'account.json', {}, timeout, k)
    return {'plan': a.get('plan_name'), 'searches_per_month': a.get('searches_per_month'),
            'searches_left': a.get('total_searches_left'), 'per_hour': a.get('account_rate_limit_per_hour'),
            'this_hour': a.get('this_hour_searches')}


def state_word(cfg):
    """One word for doctor.py preflight; reads only files."""
    if not settings(cfg).get('enabled', True):
        return 'off'
    if not key():
        return 'no key'
    held = paused()
    return f'paused ({held[0]}), {held[1]} min left' if held else 'ready'


def doctor(cfg, query):
    """Can this machine use the stand-in? The account (free), then one live search (one paid search, or none when the
    service still has the same question from the last hour). A search that works ends a pause."""
    out = {'enabled': bool(settings(cfg).get('enabled', True)), 'key': bool(key())}
    if not out['enabled'] or not out['key']:
        return out
    try:
        out['account'] = account(cfg)
        t0 = time.monotonic()
        found, _cached = search(query, cfg, float(settings(cfg)['timeout_s']), cache=False)
        out.update(ok=True, query=query, results=len(found), seconds=round(time.monotonic() - t0, 1),
                   with_length=sum(1 for r in found if r.get('length')), first=(found[0]['title'][:70] if found else None))
        block_file().unlink(missing_ok=True)
    except Failure as e:
        out.update(ok=False, error=e.kind, detail=e.detail or None)
    g = settings(cfg, 'google')
    if out.get('ok') and g.get('enabled', True):
        # the stand-in for `google videos`: the same account, one more live search
        try:
            t0 = time.monotonic()
            found, _cached = search(query, cfg, float(g['timeout_s']), cache=False, kind='google')
            out['google'] = {'ok': True, 'results': len(found), 'seconds': round(time.monotonic() - t0, 1),
                             'with_length': sum(1 for r in found if r.get('length')),
                             'first': found[0]['title'][:70] if found else None, 'rounds': g.get('rounds') or 'all'}
        except Failure as e:
            out['google'] = {'ok': False, 'error': e.kind, 'detail': e.detail or None}
    return out
