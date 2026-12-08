"""Searches through serpapi.com, for what SearXNG's own engines do not give a machine.

- kind `youtube`: YouTube's own search, the stand-in for the `youtube` engine when that engine gives nothing.
- kind `google`: Google's web results on YouTube, the stand-in for `google videos`.
- kind `images`: Google Images, asked next to the image lane's `web` engines.

The keys are the lines of <state>/serpapi_key.txt (or the environment variable SERPAPI_API_KEY): one key a line,
what follows a # is a comment. They are used in the order they are written: a request goes out with the first key
that is not set aside. A key whose account is out of searches, over its hour, or refused is set aside for a while,
and the same request goes out with the next key. While every key is set aside the service is not asked.
<state>/serpapi_block.json keeps this under a short hash of each key, never the key itself.

SerpApi takes the key only as a URL parameter (a header is refused), so no URL of this module ever reaches an error
text or an output: an error is a short word plus what the service itself said, with the key cut out. A key is named
by its place in the file ("2/3").

One search is one paid request of the key's account (the free plan has 250 a month); the service does not count a
search that failed. Answers are kept for searxng.cache_ttl_s like every other query; an empty answer is kept too,
it was paid for as well.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse

from . import common as C
from . import searx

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
# Google Images, in the image lane's rounds of the groups named in `groups`. Measured on 2026-12-07 with the four
# search hints of one shot: about 100 pictures a search, each with the page it stands on and the size Google states;
# a search took 4.5 to 24 s. Most of an answer stands on hosts the skill never uses (config/blocklist.yml:
# marketplaces, social networks, stock agencies), so those are left out before `keep` is counted.
# An answer can take longer than a round waits: one took the service 41 s, was paid for and was lost. The service
# keeps an answer for an hour and hands it out again at once and at no cost (measured the same day), so a query
# that got no answer in time is asked again in the shot's next image round (`late`, `picked_up`; `pickup_s`).
ENGINE_IMAGES = 'serpapi.images'
IMAGES_DEFAULTS = {'enabled': True, 'url': 'https://serpapi.com', 'groups': ['web'], 'queries': 2, 'keep': 30,
                   'timeout_s': 30, 'pickup_s': 3000, 'cooldown_s': 21600, 'retry_s': 300,
                   'params': {'gl': 'us', 'hl': 'en'}}
KINDS = {'youtube': (DEFAULTS, 'video', 'youtube_backup'), 'google': (GOOGLE_DEFAULTS, 'video', 'google_backup'),
         'images': (IMAGES_DEFAULTS, 'image', 'google_images')}
NOTHING = "hasn't returned any results"          # the service's words for an empty answer (not a failure)
_WATCH = re.compile(r'^https?://(?:www\.|m\.)?(?:youtube\.com/watch\?(?:[^#]*&)?v=|youtu\.be/)[A-Za-z0-9_-]{11}')
_LOCK = threading.Lock()                         # the block file is read and written as one step


class Failure(Exception):
    """kind: no_key | bad_key | quota | unreachable | http_NNN | error. detail: the service's own words, never a URL."""

    def __init__(self, kind, detail=''):
        super().__init__(kind)
        self.kind, self.detail = kind, detail


def settings(cfg, kind='youtube'):
    """The settings of one use: `youtube` (video.youtube_backup), `google` (video.google_backup) or `images`
    (image.google_images)."""
    base, lane, name = KINDS[kind]
    return C.deep_merge(base, ((cfg or {}).get(lane) or {}).get(name) or {})


# ------------------------------------------------------------------ the keys, and which of them are set aside
def keys():
    """The keys of this machine, in the order they are written: one a line; what follows a # is a comment."""
    text = os.environ.get('SERPAPI_API_KEY') or ''
    if not text.strip():
        p = C.state_dir() / 'serpapi_key.txt'
        text = p.read_text(encoding='utf-8', errors='replace') if p.exists() else ''
    out = []
    for line in text.splitlines():
        for k in re.findall(r'[A-Za-z0-9_-]{20,}', line.split('#', 1)[0]):
            if k not in out:
                out.append(k)
    return out


def key():
    """The key a request would go out with now: the first one that is not set aside. None without a key."""
    ks = keys()
    return next((k for k in ks if not aside(k)), ks[0] if ks else None)


def _clean(text, k):
    text = str(text or '')
    return C.scrub(text.replace(k, '***') if k else text)[:200]


def block_file():
    return C.state_dir() / 'serpapi_block.json'


def _blocks():
    b = C.read_json(block_file())
    return b if isinstance(b, dict) else {}


def _mark(k):
    """What a key is filed under: a short hash, so that the file never holds a key."""
    return hashlib.sha256(k.encode()).hexdigest()[:10]


def _held(entry):
    left = float((entry or {}).get('until') or 0) - time.time()
    return (str(entry.get('why') or 'error'), max(1, round(left / 60))) if left > 0 else None


def aside(k):
    """→ (kind, minutes left) while this key is set aside, else None."""
    return _held((_blocks().get('keys') or {}).get(_mark(k)))


def set_aside(k, kind, detail, seconds):
    """This key is not used for `seconds`: its account is out of searches or over its hour, or the key is refused."""
    with _LOCK:
        b = _blocks()
        live = {m: e for m, e in (b.get('keys') or {}).items() if _held(e)}
        live[_mark(k)] = {'until': time.time() + float(seconds), 'why': kind, 'detail': detail, 'noted': time.time()}
        C.write_json(block_file(), dict(b, keys=live))


def take_back(k):
    """A key that was set aside is used again (its account has searches again, or the key is accepted again)."""
    with _LOCK:
        b = _blocks()
        live = {m: e for m, e in (b.get('keys') or {}).items() if _held(e) and m != _mark(k)}
        _write(dict(b, keys=live))


def _write(b):
    b = {a: v for a, v in b.items() if not (a == 'keys' and not v)}
    if _held(b) or b.get('keys'):
        C.write_json(block_file(), b)
    else:
        block_file().unlink(missing_ok=True)


def paused():
    """→ (kind, minutes left) while the service is not to be asked, else None: after a network or server error, or
    while every key is set aside (then until the first of them is due again)."""
    held = _held(_blocks())
    if held:
        return held
    each = [aside(k) for k in keys()]
    return min(each, key=lambda x: x[1]) if each and all(each) else None


def pause(kind, detail, seconds):
    """The service as a whole is left alone for `seconds` (a network or server error: no key would fare better)."""
    with _LOCK:
        C.write_json(block_file(), dict(_blocks(), until=time.time() + float(seconds), why=kind, detail=detail,
                                        noted=time.time()))


def resume():
    """A search worked: the pause of the service as a whole is over. Keys that are set aside stay so."""
    with _LOCK:
        b = _blocks()
        _write({'keys': {m: e for m, e in (b.get('keys') or {}).items() if _held(e)}})


def _get(base, path, params, timeout, k):
    """One request with one key → the decoded JSON. Raises Failure; nothing of the URL is in it."""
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


def ask(bc, path, params, timeout, among=None):
    """One request, with the first key that is not set aside → (the decoded JSON, that key's place in the file).
    A key that answers "out of searches", "over the hour" or "refused" is set aside (an hour for the hourly limit,
    cooldown_s otherwise) and the request goes out again with the next key; any other failure is raised as it is.
    `among`: the keys to go through. A round takes them once for all its queries, so that what one query finds out
    about a key does not change what another one, sent at the same time, asks."""
    ks = keys()
    if not ks:
        raise Failure('no_key')
    last = None
    for k in ([x for x in ks if not aside(x)] if among is None else among):
        try:
            return _get(bc['url'], path, params, timeout, k), ks.index(k) + 1 if k in ks else 1
        except Failure as e:
            if e.kind not in ('quota', 'bad_key'):
                raise
            hourly = e.kind == 'quota' and ('hour' in e.detail.lower() or 'throughput' in e.detail.lower())
            set_aside(k, e.kind, e.detail, 3600 if hourly else float(bc['cooldown_s']))
            last = e
    if last:
        raise last
    held = paused()
    raise Failure(held[0] if held else 'quota', 'every key is set aside')


# ------------------------------------------------------------------ an answer → rows shaped like SearXNG results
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


def _whole(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return 0


def image_rows(data):
    """A SerpApi answer of Google Images → results shaped like SearXNG image results (engine `serpapi.images`), in
    Google's order: the picture's own address (`img_src`), the page it stands on (`url`), Google's small preview
    (`thumbnail_src`), the size Google states (`resolution`) and the site's name (`source`). A row without a picture
    address is left out."""
    out = []
    for v in data.get('images_results') or []:
        src, page, thumb = str(v.get('original') or ''), str(v.get('link') or ''), str(v.get('thumbnail') or '')
        if not src.startswith('http'):
            continue
        w, h = _whole(v.get('original_width')), _whole(v.get('original_height'))
        out.append({'engine': ENGINE_IMAGES, 'engines': [ENGINE_IMAGES], 'url': page if page.startswith('http') else src,
                    'img_src': src, 'thumbnail_src': thumb if thumb.startswith('http') else None,
                    'resolution': f'{w} x {h}' if w and h else None, 'title': str(v.get('title') or ''),
                    'source': str(v.get('source') or ''), 'content': ''})
    return out


def usable(row, domains):
    """Does the picture stand on a host the skill uses at all? `domains`: the blocklist's hosts, checked against the
    picture's address and its page, as searx.process() does for every result."""
    return not any(searx.host_in(searx.host_of(str(row.get(k) or '')), domains) for k in ('img_src', 'url'))


# ------------------------------------------------------------------ searches
def search(q, cfg, timeout, among=None, cache=True, kind='youtube', used=None):
    """One query → (rows, from cache: bool). Raises Failure. `kind`: `youtube` (YouTube's own search), `google`
    (Google's web results for the query on YouTube) or `images` (Google Images). `among`: see ask(). `used`: a list
    that gets the place of the key that answered."""
    bc = settings(cfg, kind)
    extra = {str(a): str(b) for a, b in (bc.get('params') or {}).items()}
    params = ({'engine': 'google_images', 'q': q, **extra} if kind == 'images'
              else {'engine': 'google', 'q': f"{q} site:{bc['site']}", **extra} if kind == 'google'
              else {'engine': 'youtube', 'search_query': q, **extra})
    h = hashlib.sha1(json.dumps(['serpapi1', sorted(params.items())]).encode()).hexdigest()[:20]
    path = C.cache_dir('search') / f'serpapi_{h}.json'
    hit = C.read_json(path) if cache else None
    if hit and time.time() - float(hit.get('t') or 0) < float(cfg['searxng']['cache_ttl_s']):
        return hit['rows'], True
    data, place = ask(bc, 'search.json', params, timeout, among)
    if used is not None:
        used.append(place)
    found = (image_rows if kind == 'images' else google_rows if kind == 'google' else rows)(data)
    C.write_json(path, {'t': time.time(), 'q': q, 'rows': found})
    return found, False


def _round(queries, cfg, left, kind, info, owed=()):
    """The first queries of a round, sent at the same time → ([(query, rows)], what happened).
    `owed`: queries of an earlier round that got no answer in time; they are asked first, on top of the round's own.
    Kind `images` only: a query whose answer did not come within the time is named in `late`, and the service is
    not paused for it (the answer is on its way, see IMAGES_DEFAULTS)."""
    bc = settings(cfg, kind)
    ks = keys()
    if not ks:
        return [], dict(info, reason='no_key')
    held = paused()
    if held:
        return [], dict(info, reason=held[0], paused_min=held[1])
    todo = [q for q in queries if q][:max(1, int(bc['queries']))] if queries else []
    todo = [q for q in owed if q and q not in todo] + todo
    t = min(float(bc['timeout_s']), float(left()) - 2)
    if not todo or t < 4:
        return [], dict(info, reason='no_time' if todo else 'no_queries')
    among, used = [k for k in ks if not aside(k)], []

    def one(q):
        try:
            found, cached = search(q, cfg, t, among, kind=kind, used=used)
            return q, found, cached, None
        except Failure as e:
            return q, [], False, e

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(todo)) as ex:
        answers = list(ex.map(one, todo))
    late = [q for q, _r, _c, e in answers
            if e and kind == 'images' and e.kind == 'unreachable' and 'Timeout' in e.detail]
    fails = [e for q, _r, _c, e in answers if e and q not in late]
    good = [(q, r, c) for q, r, c, e in answers if not e]
    if late:
        info.update(late=late, **({} if good or fails else {'reason': 'late'}))
    if fails:
        e = fails[0]
        if e.kind in ('quota', 'bad_key'):
            held = paused()                          # every key was set aside on the way
            wait = held[1] if held else None
        else:
            pause(e.kind, e.detail, float(bc['retry_s']))
            wait = max(1, round(float(bc['retry_s']) / 60))
        info.update(reason=e.kind, detail=e.detail or None, paused_min=wait)
    if not good:
        return [], {a: b for a, b in info.items() if b is not None}
    info.update(used=True, searches=sum(1 for _q, _r, c in good if not c) + len(fails) + len(late),
                cached=sum(1 for _q, _r, c in good if c) or None, results=sum(len(r) for _q, r, _c in good),
                key=f'{max(used)}/{len(ks)}' if used and len(ks) > 1 else None)   # with several keys: which one answered
    return [(q, r) for q, r, _c in good], {a: b for a, b in info.items() if b is not None}


def backup(queries, cfg, left, why, kind='youtube'):
    """The round's queries, sent to YouTube's search (or, kind `google`, to Google's web results on YouTube) through
    SerpApi → ([(query, rows)], what happened).
    `left()` → seconds the step still has. `why`: what made the stand-in necessary (it is only passed on).
    The second value is None when the stand-in is switched off."""
    if not settings(cfg, kind).get('enabled', True):
        return [], None
    return _round(queries, cfg, left, kind, {'used': False, 'why': why})


def images_wanted(cfg, group):
    """Is Google Images asked in a round of this engine group of the image lane?"""
    bc = settings(cfg, 'images')
    return bool(bc.get('enabled', True) and group in [str(x) for x in bc.get('groups') or []])


def images(queries, cfg, left, min_short=0, owed=()):
    """The round's first queries, sent to Google Images through SerpApi → ([(query, rows)], what happened).
    `owed`: queries of an earlier round of the shot that got no answer in time (`late` there); they are asked again
    here, and `picked_up` counts those that are answered now. `queries` may be empty then.
    Of an answer the pictures on a host of the blocklist (usable) and those Google states smaller than `min_short`
    on their short side are left out, and so are the thumbnails of videos (image.video_thumbnail_hosts); the first
    `keep` of the rest are taken, in Google's order: `left_out` counts them as `blocklist`, `video_thumbnail`, `small`
    and `beyond_keep`. The second value is None when it is switched off."""
    bc = settings(cfg, 'images')
    if not bc.get('enabled', True):
        return [], None
    found, info = _round(queries, cfg, left, 'images', {'used': False}, owed)
    if owed and any(q in owed for q, _r in found):
        info['picked_up'] = sum(1 for q, _r in found if q in owed)
    domains = ((cfg or {}).get('blocklist') or {}).get('domains') or []
    videos = ((cfg or {}).get('image') or {}).get('video_thumbnail_hosts') or []
    keep, out = max(1, int(bc['keep'])), []
    left_out = {'blocklist': 0, 'video_thumbnail': 0, 'small': 0, 'beyond_keep': 0}
    for q, given in found:
        mine = []
        for r in given:
            m = re.search(r'(\d+)\s*x\s*(\d+)', str(r.get('resolution') or ''))
            if not usable(r, domains):
                left_out['blocklist'] += 1
            elif searx.video_thumbnail(r.get('img_src'), r.get('url'), videos):
                left_out['video_thumbnail'] += 1     # it would be dropped later anyway: here it does not use up `keep`
            elif m and min_short and min(int(m.group(1)), int(m.group(2))) < int(min_short):
                left_out['small'] += 1
            elif len(mine) >= keep:
                left_out['beyond_keep'] += 1
            else:
                mine.append(r)
        out.append((q, mine))
    if info.get('used') and any(left_out.values()):
        info['left_out'] = {a: n for a, n in left_out.items() if n}
    return out, info


# ------------------------------------------------------------------ the accounts, and what doctor.py asks
def account(cfg, timeout=15, k=None):
    """What one key's account has left (the key in use when none is named); this request is free. Raises Failure."""
    k = k or key()
    if not k:
        raise Failure('no_key')
    a = _get(settings(cfg)['url'], 'account.json', {}, timeout, k)
    return {'plan': a.get('plan_name'), 'searches_per_month': a.get('searches_per_month'),
            'searches_left': a.get('total_searches_left'), 'per_hour': a.get('account_rate_limit_per_hour'),
            'this_hour': a.get('this_hour_searches')}


def accounts(cfg, timeout=15):
    """Every key's account, in the order of the file (free requests) → [{key: its place, plan, searches_left, …} or
    {key, error, detail}]. A key that was set aside and whose account can search again is taken back; one that is
    still set aside says so in `set_aside`."""
    out = []
    for n, k in enumerate(keys(), 1):
        row = {'key': n}
        try:
            row.update(account(cfg, timeout, k))
        except Failure as e:
            row.update({a: b for a, b in (('error', e.kind), ('detail', e.detail)) if b})
        held = aside(k)
        if held and 'error' not in row:
            left, hour, cap = row.get('searches_left'), row.get('this_hour'), row.get('per_hour')
            spent = left is not None and float(left) <= 0
            full = hour is not None and cap and float(hour) >= float(cap)
            if not spent and not full:
                take_back(k)
                held = None
        if held:
            row['set_aside'] = f'{held[0]}, {held[1]} min left'
        out.append(row)
    return out


def state_word(cfg, kind='youtube'):
    """One word for doctor.py preflight; reads only files."""
    if not settings(cfg, kind).get('enabled', True):
        return 'off'
    ks = keys()
    if not ks:
        return 'no key'
    held = paused()
    if held:
        return f'paused ({held[0]}), {held[1]} min left'
    return 'ready' if len(ks) == 1 else f'ready ({sum(1 for k in ks if not aside(k))} of {len(ks)} keys)'


def doctor(cfg, query, image_query=None):
    """Can this machine use SerpApi? Every key's account (free), then one live search for each use that is switched
    on: the `youtube` stand-in, the `google videos` stand-in and, with `image_query`, Google Images (one paid search
    each, or none when the service still has the same question from the last hour). A search that works ends the
    pause of the service."""
    ks = keys()
    out = {'enabled': bool(settings(cfg).get('enabled', True)), 'key': bool(ks)}
    if len(ks) > 1:
        out['keys'] = len(ks)
    im = settings(cfg, 'images')
    if not ks or not (out['enabled'] or (im.get('enabled', True) and image_query)):
        return out
    each = accounts(cfg)
    if len(ks) > 1:
        out['accounts'] = each                       # one line a key, by its place in the file
    fine = [a for a in each if 'error' not in a]
    now = ks.index(key()) + 1
    mine = next((a for a in fine if a['key'] == now), fine[0] if fine else None)
    if not mine:                                     # no key is accepted
        out.update({a: b for a, b in (('ok', False), ('error', each[0].get('error')), ('detail', each[0].get('detail')))
                    if b is not None})
        return out
    out['account'] = {a: b for a, b in mine.items() if a not in ('key', 'set_aside')}
    if out['enabled']:
        try:
            t0 = time.monotonic()
            found, _cached = search(query, cfg, float(settings(cfg)['timeout_s']), cache=False)
            out.update(ok=True, query=query, results=len(found), seconds=round(time.monotonic() - t0, 1),
                       with_length=sum(1 for r in found if r.get('length')), first=(found[0]['title'][:70] if found else None))
            resume()
        except Failure as e:
            out.update(ok=False, error=e.kind, detail=e.detail or None)
    g = settings(cfg, 'google')
    if out.get('ok') and g.get('enabled', True):
        # the stand-in for `google videos`: the same accounts, one more live search
        try:
            t0 = time.monotonic()
            found, _cached = search(query, cfg, float(g['timeout_s']), cache=False, kind='google')
            out['google'] = {'ok': True, 'results': len(found), 'seconds': round(time.monotonic() - t0, 1),
                             'with_length': sum(1 for r in found if r.get('length')),
                             'first': found[0]['title'][:70] if found else None, 'rounds': g.get('rounds') or 'all'}
        except Failure as e:
            out['google'] = {'ok': False, 'error': e.kind, 'detail': e.detail or None}
    if out.get('ok') is not False and im.get('enabled', True) and image_query:
        # Google Images for the image lane: the same accounts, one more live search
        try:
            t0 = time.monotonic()
            found, _cached = search(image_query, cfg, float(im['timeout_s']), cache=False, kind='images')
            out['images'] = {'ok': True, 'query': image_query, 'results': len(found),
                             'seconds': round(time.monotonic() - t0, 1),
                             'usable': sum(1 for r in found if usable(r, ((cfg or {}).get('blocklist') or {}).get('domains') or [])),
                             'with_size': sum(1 for r in found if r.get('resolution')),
                             'first': found[0]['title'][:70] if found else None, 'groups': im.get('groups') or []}
            resume()
        except Failure as e:
            out['images'] = {'ok': False, 'error': e.kind, 'detail': e.detail or None}
    return out
