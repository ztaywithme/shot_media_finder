"""SearXNG queries and what happens to their results: canonical keys, blocklist, duplicates, per-engine caps."""
from __future__ import annotations

import collections
import hashlib
import json
import re
import time
import urllib.parse

from . import common as C

YT_ID = re.compile(r'(?:[?&]v=|youtu\.be/|/embed/|/shorts/|/live/)([A-Za-z0-9_-]{11})')
IMG_EXT = ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.tif', '.tiff', '.bmp', '.avif')
IA_STOP = {'video', 'videos', 'footage', 'photo', 'photos', 'photograph', 'picture', 'pictures', 'image', 'images',
           'stock', 'vintage', 'retro', 'old', 'the', 'a', 'an', 'of', 'in', 'on', 'at', 'and', 'with', 'for', 'clip',
           'film', 'archive', 'archival', 'historic', 'historical'}


def host_of(url):
    try:
        h = urllib.parse.urlsplit(url if '://' in url else 'https:' + url).hostname or ''
    except ValueError:
        return ''
    h = h.lower()
    return h[4:] if h.startswith('www.') else h


def _any_ending(host, name):
    """`name` as a label run of `host`, followed only by a country-style ending: com, de, co.uk, com.au."""
    labels, want = host.split('.'), name.split('.')
    for i in range(len(labels) - len(want)):
        if labels[i:i + len(want)] == want:
            tail = labels[i + len(want):]
            if 1 <= len(tail) <= 2 and all(len(t) <= 3 for t in tail):
                return True
    return False


def host_in(host, suffixes):
    """Is `host` one of `suffixes`, or under one? "example.com" also covers "cdn.example.com".
    "example.*" covers the name under any country ending: example.com, www.example.de, example.co.uk."""
    host = str(host or '').lower()
    for s in suffixes or []:
        s = str(s).strip().lower().strip('.')
        if s.endswith('.*'):
            if _any_ending(host, s[:-2]):
                return True
        elif s and (host == s or host.endswith('.' + s)):
            return True
    return False


def video_key(url):
    """→ (key, host). YouTube videos share one key whatever the URL form."""
    host = host_of(url)
    if host_in(host, ('youtube.com', 'youtu.be', 'youtube-nocookie.com')):
        m = YT_ID.search(url)
        if m:
            return f'yt:{m.group(1)}', 'youtube.com'
    p = urllib.parse.urlsplit(url)
    return f'url:{host}{p.path.rstrip("/")}' + (f'?{p.query}' if p.query and host != 'archive.org' else ''), host


def image_key(src):
    if src.startswith('ia:'):
        return src
    p = urllib.parse.urlsplit(src if '://' in src else 'https:' + src)
    path = p.path
    q = '' if path.lower().endswith(IMG_EXT) else ('?' + p.query if p.query else '')
    return f'img:{(p.hostname or "").lower()}{path}{q}'


def parse_len(v):
    """SearXNG 'length': seconds, 'm:ss' or 'h:mm:ss' → seconds or None."""
    if v is None or v == '':
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    try:
        if ':' in s:
            parts = [float(x) for x in s.split(':')]
            sec = 0.0
            for x in parts:
                sec = sec * 60 + x
            return sec
        return float(s)
    except ValueError:
        return None


def parse_res(v):
    m = re.search(r'(\d{2,5})\s*[x×]\s*(\d{2,5})', str(v or ''))
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


def excluded(key, url, exclude):
    for e in exclude or []:
        e = str(e)
        if not e:
            continue
        if e == key or e == url or (e.startswith('yt:') and key.startswith(e.split('@')[0])):
            return True
    return False


def video_thumbnail(src, page, hosts):
    """Is this picture the thumbnail of a video? It is when the picture, or the page it stands on, is on one of
    `hosts` (image.video_thumbnail_hosts: YouTube's picture host and its watch pages). A thumbnail is what an
    uploader made to draw a click: small, often lettered over, and often made by an AI generator."""
    return bool(hosts) and (host_in(host_of(src), hosts) or host_in(host_of(page), hosts))


def process(results, lane, per_engine, blocklist, exclude, seen, allowed_hosts=None, shot_dur=None, limits=None,
            caps=None):
    """Raw SearXNG results → (kept candidates, kept per engine, dropped per reason). `seen` is updated in place.
    The engine cap is applied after the blocklist and the duplicate filter, so junk does not use up an engine's quota.
    `caps`: {engine: its own cap}, for an engine that may give more than `per_engine`.
    `limits['video_hosts']` (image lane): a picture on one of these hosts, or whose page is on one, is the thumbnail
    of a video and is left out (`video_thumbnail`)."""
    limits, caps = limits or {}, caps or {}
    from . import wikimedia
    no_wikimedia = wikimedia.agent() is None         # no contact is set: nothing on its servers is offered
    domains = blocklist.get('domains') or []
    channels = {str(c).strip().lower() for c in blocklist.get('youtube_channels') or []}
    words = [str(w).lower() for w in blocklist.get('title_keywords') or [] if str(w).strip()]
    kept, count, dropped = [], collections.Counter(), collections.Counter()
    for r in results or []:
        eng = r.get('engine') or (r.get('engines') or ['?'])[0]
        title = str(r.get('title') or '')
        page = str(r.get('url') or '')
        if lane == 'video':
            if not page.startswith('http'):
                dropped['no_url'] += 1
                continue
            key, host = video_key(page)
            media_url = f'https://www.youtube.com/watch?v={key[3:]}' if key.startswith('yt:') else page
            if '/shorts/' in page:
                dropped['vertical_short'] += 1
                continue
            if allowed_hosts and not host_in(host, allowed_hosts):
                dropped['host_not_allowed'] += 1
                continue
        else:
            src = str(r.get('img_src') or '')
            if src.startswith('//'):
                src = 'https:' + src
            if not (src.startswith('http') or src.startswith('ia:')):
                dropped['no_img_src'] += 1
                continue
            # a result may name its own key: one scanned page is one picture whichever server hands it out
            key = str(r.get('key') or image_key(src))
            host, media_url = ('archive.org' if src.startswith('ia:') else host_of(src)), src
        author = str(r.get('author') or r.get('source') or '')
        if no_wikimedia and (wikimedia.ours(media_url) or (lane == 'image' and wikimedia.ours(r.get('thumbnail_src')))):
            dropped['wikimedia_no_contact'] += 1
            continue
        if host_in(host, domains) or host_in(host_of(page), domains):
            dropped['blocklist_domain'] += 1
            continue
        if lane != 'video' and video_thumbnail(media_url, page, limits.get('video_hosts')):
            dropped['video_thumbnail'] += 1
            continue
        if author.strip().lower() in channels:
            dropped['blocklist_channel'] += 1
            continue
        if any(w in title.lower() for w in words):
            dropped['blocklist_title'] += 1
            continue
        if key in seen:
            dropped['duplicate'] += 1
            continue
        if excluded(key, media_url, exclude):
            dropped['excluded_media'] += 1
            continue
        cand = {'key': key, 'url': media_url, 'page_url': page, 'title': title[:200], 'author': author[:120],
                'host': host, 'engine': eng, 'engines': list(r.get('engines') or [eng])}
        if lane == 'video':
            length = parse_len(r.get('length'))
            if length is not None:
                if shot_dur and length < float(shot_dur):
                    dropped['too_short'] += 1
                    continue
                if limits.get('max_duration_s') and length > limits['max_duration_s']:
                    dropped['too_long'] += 1
                    continue
            cand.update(length_s=length, thumbnail=r.get('thumbnail') or r.get('thumbnail_src'),
                        published=str(r.get('publishedDate') or '')[:10] or None,
                        content=str(r.get('content') or '')[:240])
        else:
            w, h = parse_res(r.get('resolution'))
            if w and h and limits.get('min_short') and min(w, h) < limits['min_short']:
                dropped['declared_too_small'] += 1
                continue
            thumb = str(r.get('thumbnail_src') or r.get('thumbnail') or '')
            if thumb.startswith('//'):
                thumb = 'https:' + thumb
            cand.update(img_src=media_url, thumbnail_src=thumb if thumb.startswith('http') else None,
                        declared_w=w, declared_h=h, content=str(r.get('content') or '')[:240])
        if count[eng] >= int(caps.get(eng, per_engine)):
            dropped['engine_cap'] += 1
            continue
        count[eng] += 1
        seen.add(key)
        kept.append(cand)
    return kept, dict(count), dict(dropped)


def rank_videos(cands, terms):
    """Order for deep reading: title words shared with the shot, several engines agreeing, sane length."""
    terms = {t for t in terms if len(t) >= 3}

    def score(c):
        words = set(re.findall(r'[a-z0-9]+', (c.get('title') or '').lower()))
        s = len(words & terms) + 0.5 * (len(c.get('engines') or []) - 1)
        length = c.get('length_s')
        if length and length > 1800:
            s -= 1.0
        return -s
    return sorted(cands, key=score)


def tokens(*texts):
    out = set()
    for t in texts:
        out |= set(re.findall(r'[a-z0-9]+', str(t or '').lower()))
    return out


# ------------------------------------------------------------------ did the engine answer the question?
# Words that say nothing about the subject: any picture page may carry them.
VAGUE = IA_STOP | {'photography', 'portrait', 'press', 'news', 'newspaper', 'headline', 'page', 'free', 'best', 'top',
                   'new', 'hd', '4k', 'wallpaper', 'wallpapers', 'background', 'collection', 'history', 'from', 'by',
                   'to', 'is', 'its', 'or', 'was', 'how', 'what', 'why', 'this', 'that', 'early', 'late', 'era',
                   'broadcast', 'television', 'report', 'coverage', 'period', 'evening', 'show', 'full', 'official',
                   'original', 'documentary', 'interview', 'youtube'}


def names_subject(title, shot):
    """Does a video's title name what the shot shows? → the number of words it shares with the shot's subject and
    shot idea, or 0 when they are fewer than two or none of them is a word of the subject itself. ("Pioneer Stereo
    Double Cassette Deck … Product Demo" names a dual-cassette deck; "Cassette Play Sound Effect" does not.)"""
    own = set(query_terms((shot.get('subject') or {}).get('entity')))
    words = own | set(query_terms(shot.get('shot_idea')))
    said = set(re.findall(r'[a-z0-9]+', str(title or '').lower()))
    return len(said & words) if len(said & words) >= 2 and said & own else 0


def query_terms(q):
    """The words of a query that an answer to it should show somewhere: 3+ characters, not vague. A year alone
    proves nothing (anything can be "1981"), so numbers count only when the query has fewer than two other words."""
    words = {w for w in re.findall(r'[a-z0-9]+', str(q or '').lower()) if len(w) >= 3 and w not in VAGUE}
    named = {w for w in words if not w.isdigit()}
    return sorted(named if len(named) >= 2 else words)


def on_query(r, terms):
    text = ' '.join(str(r.get(k) or '') for k in ('title', 'content', 'url', 'img_src')).lower()
    return any(t in text for t in terms)


def split_off_query(results, q, min_batch=4, min_share=0.15):
    """Some engines answer a question they cannot serve with their front page (trending pictures: cats, sunsets,
    celebrities). One engine's answer to one query is dropped as a whole when almost none of its results shows any
    word of that query. → (kept results, {engine: [results showing a query word, results]}, dropped engines)"""
    terms = query_terms(q)
    by = collections.OrderedDict()
    for r in results or []:
        by.setdefault(r.get('engine') or (r.get('engines') or ['?'])[0], []).append(r)
    kept, share, off = [], {}, []
    for eng, rows in by.items():
        hits = sum(1 for r in rows if on_query(r, terms)) if terms else len(rows)
        share[eng] = [hits, len(rows)]
        if terms and len(rows) >= min_batch and hits < min_share * len(rows):
            off.append(eng)
    for r in results or []:
        if (r.get('engine') or (r.get('engines') or ['?'])[0]) not in off:
            kept.append(r)
    return kept, share, off


# ------------------------------------------------------------------ network
def query(base_url, q, category, engines=None, timeout=20):
    """One SearXNG request → response dict. Raises on connection / HTTP / JSON errors.
    With `engines`, only those are asked. The category is then left out on purpose: SearXNG adds every enabled engine
    of a category that is named next to an engine list, which turns each engine group into "all engines"."""
    params = {'q': q, 'format': 'json', 'safesearch': 0, 'pageno': 1}
    if engines:
        params['engines'] = ','.join(engines)
    else:
        params['categories'] = category
    url = base_url.rstrip('/') + '/search?' + urllib.parse.urlencode(params)
    data, _u, _ct = C.http_get(url, timeout=timeout, max_bytes=20_000_000, headers={'Accept': 'application/json'})
    return json.loads(data.decode('utf-8', 'replace'))


def cached_query(base_url, q, category, engines, timeout, ttl):
    """The same question is not sent twice within ttl (answers with results only)."""
    h = hashlib.sha1(json.dumps(['v2', q, category, sorted(engines or [])]).encode()).hexdigest()[:20]
    path = C.cache_dir('search') / f'{h}.json'
    hit = C.read_json(path)
    if hit and time.time() - float(hit.get('t') or 0) < ttl:
        hit['resp']['_cached'] = True
        return hit['resp']
    resp = query(base_url, q, category, engines, timeout)
    slim = {'results': resp.get('results') or [], 'unresponsive_engines': resp.get('unresponsive_engines') or []}
    if slim['results']:
        C.write_json(path, {'t': time.time(), 'q': q, 'resp': slim})
    return slim


def ia_terms(q, k=4):
    words = [w for w in re.findall(r'[A-Za-z0-9]+', q) if w.lower() not in IA_STOP and len(w) > 1]
    return words[:k]


def ia_search(q, mediatype, rows=8, timeout=15):
    """archive.org advanced search → results shaped like SearXNG ones (engine 'archive.org')."""
    terms = ia_terms(q)
    if not terms:
        return []
    params = [('q', f"({' AND '.join(terms)}) AND mediatype:{mediatype}"), ('rows', rows), ('page', 1), ('output', 'json')]
    params += [('fl[]', f) for f in ('identifier', 'title', 'creator', 'year', 'description')]
    data, _u, _ct = C.http_get('https://archive.org/advancedsearch.php?' + urllib.parse.urlencode(params),
                               timeout=timeout, max_bytes=3_000_000)
    docs = ((json.loads(data.decode('utf-8', 'replace')).get('response') or {}).get('docs')) or []
    out = []
    for d in docs:
        ident = d.get('identifier')
        if not ident:
            continue
        creator = d.get('creator')
        desc = d.get('description')
        r = {'engine': 'archive.org', 'engines': ['archive.org'], 'url': f'https://archive.org/details/{ident}',
             'title': str(d.get('title') or ident), 'author': ', '.join(creator) if isinstance(creator, list) else (creator or ''),
             'content': re.sub(r'<[^>]+>', ' ', ' '.join(desc) if isinstance(desc, list) else str(desc or ''))[:240],
             'publishedDate': str(d.get('year') or '')}
        thumb = f'https://archive.org/services/img/{ident}'
        if mediatype == 'image':
            r.update(img_src=f'ia:{ident}', thumbnail_src=thumb)
        else:
            r.update(thumbnail=thumb)
        out.append(r)
    return out


def ia_best_image(ident, max_bytes, timeout=15):
    """The largest original JPEG/PNG of an archive.org item → URL or None."""
    data, _u, _ct = C.http_get(f'https://archive.org/metadata/{urllib.parse.quote(ident)}', timeout=timeout,
                               max_bytes=4_000_000)
    files = (json.loads(data.decode('utf-8', 'replace')).get('files')) or []
    best = None
    for f in files:
        name = str(f.get('name') or '')
        if not name.lower().endswith(('.jpg', '.jpeg', '.png')) or f.get('source') != 'original':
            continue
        try:
            size = int(f.get('size') or 0)
        except ValueError:
            size = 0
        if 0 < size <= max_bytes and (best is None or size > best[0]):
            best = (size, name)
    return f'https://archive.org/download/{urllib.parse.quote(ident)}/{urllib.parse.quote(best[1])}' if best else None
