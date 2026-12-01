"""Scanned pages on archive.org, found by the words printed on them.

archive.org holds scans of books, magazines, catalogues, hearings and reports with their text read by OCR. Two calls
turn words into a page picture:
  1. full-text search over every scan -> the items whose text holds the words;
  2. search inside one item           -> the leaves (scan pages) that hold them, with each leaf's pixel size.
A leaf is then an ordinary picture candidate: a thumbnail to read on a sheet, the full scan to measure and judge.

How the full-text search reads a query (measured, 2026-12): words written next to each other are ONE phrase;
terms that each stand in double quotes of their own must all be present somewhere in the item. So
`Copycode evaluation` finds nothing while `"Copycode" "evaluation"` finds 187 items, and
`"dual cassette" "199.95" "high-speed dubbing"` finds the Radio Shack catalogue. AND / OR are read as words.
relax() writes queries in the quoted form and shortens them step by step until something answers.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import re
import time
import urllib.parse

from . import common as C

FTS_URL = 'https://be-api.us.archive.org/fts/v1/search'
ENGINE = 'archive.org text'
MARK = re.compile(r'</?IA_FTS_MATCH>|\{\{\{|\}\}\}')
MATCHED = re.compile(r'<IA_FTS_MATCH>(.*?)</IA_FTS_MATCH>', re.S)
PHRASE = re.compile(r'"([^"]{3,})"')
WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9.'&-]*")
# Borrow-only books: their pages can be neither searched nor fetched.
LENDING = {'inlibrary', 'printdisabled', 'internetarchivebooks'}
# Words of a query that are about the search or name the kind of document; they are rarely printed on it.
FILLER = {'the', 'and', 'for', 'with', 'from', 'its', 'not', 'than', 'that', 'this', 'such', 'shall', 'may',
          'scan', 'scans', 'scanned', 'pdf', 'photo', 'photos', 'image', 'images', 'picture', 'pictures', 'text', 'page',
          'title', 'cover', 'original', 'genuine', 'printed', 'print', 'advertisement', 'advert', 'newspaper',
          'magazine', 'coverage', 'article', 'report', 'document', 'hathitrust', 'archive', 'archive.org', 'govinfo',
          'usc', 'u.s.c'}


def era_window(era):
    """'1978-1980' / '1981' / 'late 1980s' / '1992-present' -> (first year, last year), or None."""
    text = str(era or '').lower()
    years = []
    for m in re.finditer(r'\b(1[5-9]\d\d|20\d\d)(s?)\b', text):
        y = int(m.group(1))
        years += [y, y + 9] if m.group(2) else [y]
    if not years:
        return None
    return min(years), (2100 if 'present' in text or 'today' in text else max(years))


def telling(text):
    """Words worth searching, the most telling first: a number that is no year of the 1900s or 2000s (199.95, 1739),
    then a capitalised name, then a long word. The order of the query breaks ties."""
    words = []
    for w in WORD.findall(str(text or '')):
        w = w.rstrip(".'-")
        low = w.lower()
        year = w.isdigit() and len(w) == 4 and w[:2] in ('19', '20')
        if len(w) < 3 or low in FILLER or year or low in [x.lower() for x in words]:
            continue
        words.append(w)

    def weight(w):
        return (3 if any(c.isdigit() for c in w) else 0) + (2 if w[0].isupper() else 0) + (1 if len(w) >= 7 else 0)
    return sorted(words, key=lambda w: -weight(w))


def relax(q):
    """The forms of a query to try, in order. A query that already uses quotes is tried as written. Then: its
    phrases with its most telling other words, its phrases alone, and at last the most telling words of all of it,
    each in quotes of its own (5, 3, 2 of them). The last forms serve a quote that is not printed word for word."""
    q = re.sub(r'\s+', ' ', str(q or '')).strip()
    if not q:
        return []
    phrases = [p.strip() for p in PHRASE.findall(q)]
    quoted = [f'"{p}"' for p in phrases]
    forms = []
    if phrases:
        extra = telling(PHRASE.sub(' ', q))
        forms += [q, ' '.join(quoted + [f'"{w}"' for w in extra[:3]]), ' '.join(quoted)]
    every = telling(q.replace('"', ' '))
    forms += [' '.join(f'"{w}"' for w in every[:n]) for n in (5, 3, 2)]
    out = []
    for f in forms:
        if f and f not in out:
            out.append(f)
    return out[:5]


def _get_json(url, timeout):
    data, _u, _ct = C.http_get(url, timeout=timeout, max_bytes=8_000_000, headers={'Accept': 'application/json'})
    return json.loads(data.decode('utf-8', 'replace'))


def _first(v):
    while isinstance(v, list):
        v = v[0] if v else None
    return v


def fts(q, size=8, timeout=15):
    """Full-text search -> (number of items found, [{'identifier', 'doc', 'title', 'year', 'creator', 'snippet'}]).
    Only scanned texts whose pages are open to everybody are returned."""
    j = _get_json(FTS_URL + '?' + urllib.parse.urlencode({'q': q, 'size': size}), timeout)
    hits = (j.get('hits') or {})
    out = []
    for h in hits.get('hits') or []:
        f = h.get('fields') or {}
        ident = _first(f.get('identifier')) or str(h.get('_id') or '').split('|')[0]
        if not ident or _first(f.get('meta_mediatype')) not in (None, 'texts'):
            continue
        if LENDING & {str(c).lower() for c in f.get('meta_collection') or []}:
            continue
        if ident in [o['identifier'] for o in out]:  # one item can answer with several of its files
            continue
        name = str(_first(f.get('filename')) or '')
        doc = name[:-len('_hocr_searchtext.txt.gz')] if name.endswith('_hocr_searchtext.txt.gz') else ident
        snippet = MARK.sub('', ' '.join(str(x) for x in (h.get('highlight') or {}).get('text') or [])[:400])
        out.append({'identifier': ident, 'doc': doc, 'title': str(_first(f.get('meta_title')) or ident),
                    'year': _first(f.get('meta_year')), 'creator': str(_first(f.get('meta_creator')) or
                                                                       _first(f.get('meta_publisher')) or ''),
                    'snippet': re.sub(r'\s+', ' ', snippet).strip()})
    total = hits.get('total')
    return int((total.get('value') if isinstance(total, dict) else total) or 0), out


def rank_leaves(matches, most=3):
    """The answer of a search inside one item -> its best leaves, as rows {'leaf', 'w', 'h', 'hits', 'terms', 'text'}.
    A term of the query that stands on few leaves says where the page is; one that stands on hundreds (the bill
    number in a volume of hearings on that bill) says nothing. So each term weighs 1 / (leaves it stands on) and a
    leaf scores the sum over its terms: in the hearings on S. 1739, "Be it enacted" stands on one leaf, the printed
    bill. OCR spellings of one term ("S. 1739", "S- 1739", "S$.1739") count as that one term.
    A match within the first leaves is the title page or the contents, which a "title page" shot wants: it keeps
    the second place."""
    by_leaf, where = {}, {}
    for m in matches or []:
        par = (m.get('par') or [{}])[0]
        if par.get('page') is None:
            continue
        leaf = int(par['page'])
        row = by_leaf.setdefault(leaf, {'leaf': leaf, 'w': int(par.get('page_width') or 0),
                                        'h': int(par.get('page_height') or 0), 'hits': 0, 'terms': set(), 'text': ''})
        raw = str(m.get('text') or '')
        found = {re.sub(r'[^a-z0-9]+', '', t.lower()) for t in MATCHED.findall(raw)} - {''}
        row['hits'] += max(1, len(found))
        if not row['text'] or len(found) > 1:
            row['text'] = re.sub(r'\s+', ' ', MARK.sub('', raw)).strip()[:240]
        row['terms'] |= found
        for t in found:
            where.setdefault(t, set()).add(leaf)
    if not by_leaf:
        return []

    def score(leaf):
        return sum(1.0 / len(where[t]) for t in by_leaf[leaf]['terms'])
    order = sorted(by_leaf, key=lambda k: (-score(k), -by_leaf[k]['hits'], k))
    front = min(by_leaf)
    if front <= 5 and front in order[1:]:
        order.remove(front)
        order.insert(1, front)
    rows = [by_leaf[k] for k in order[:most]]
    for row in rows:
        row['terms'] = len(row['terms'])
    return rows


def pages(item, q, most=3, timeout=15):
    """The leaves of one item that hold the query, each with the address of its scan ('full') and of a small copy
    ('thumb')."""
    ident, doc = item['identifier'], item.get('doc') or item['identifier']
    meta = _get_json(f'https://archive.org/metadata/{urllib.parse.quote(ident)}', timeout)
    server, folder = meta.get('server'), meta.get('dir')
    if not server or not folder:
        return []
    inside = _get_json(f'https://{server}/fulltext/inside.php?' + urllib.parse.urlencode(
        {'item_id': ident, 'doc': doc, 'path': folder, 'q': q}), timeout)
    rows = rank_leaves(inside.get('matches'), most)
    has_zip = any(f.get('name') == f'{doc}_jp2.zip' for f in meta.get('files') or [])
    name = doc.rsplit('/', 1)[-1]                    # a book in a sub-folder: inside its zip the folder is not repeated
    for row in rows:
        leaf = row['leaf']
        row['key'] = f'iapage:{ident}/{doc}/{leaf}'  # the same page whichever of the item's servers answers
        if doc != ident and has_zip:                 # a second book inside the item: name its own scan file
            base = (f'https://{server}/BookReader/BookReaderImages.php?' + urllib.parse.urlencode(
                {'zip': f'{folder}/{doc}_jp2.zip', 'file': f'{name}_jp2/{name}_{leaf:04d}.jp2', 'id': ident, 'rotate': 0}))
            row.update(full=base + '&scale=1', thumb=base + '&scale=4')
        else:
            base = f'https://archive.org/download/{urllib.parse.quote(ident)}/page/leaf{leaf}'
            row.update(full=base + '.jpg', thumb=base + '_w400.jpg')
    return rows


def candidates(q, era=None, items=4, pages_per_item=3, left=lambda: 30.0):
    """One query -> (picture candidates shaped like SearXNG image results, what was asked and what answered)."""
    info = {'asked': q, 'query': None, 'items_found': 0, 'pages': 0, 'tried': []}
    found = []
    for form in relax(q):
        if left() < 6:
            break
        info['tried'].append(form)
        total, found = fts(form, size=max(10, items * 3), timeout=min(12, left()))
        if found:
            info.update(query=form, items_found=total)
            break
    if not found:
        return [], info
    window = era_window(era)
    if window:                                       # printed in the shot's years (or shortly after) comes first
        found.sort(key=lambda h: not (isinstance(h['year'], int) and window[0] - 1 <= h['year'] <= window[1] + 3))

    def read(item):
        if left() < 5:
            return item, []
        try:
            return item, pages(item, info['query'], pages_per_item, timeout=min(10, max(3, left())))
        except Exception:  # noqa: BLE001      (one unreadable item must not cost the others)
            return item, []

    out = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for item, rows in ex.map(read, found[:items]):
            year = item['year'] if isinstance(item['year'], int) else None
            for row in rows:
                out.append({
                    'engine': ENGINE, 'engines': [ENGINE], 'key': row.get('key'),
                    'title': f"{item['title'][:70]}{f' ({year})' if year else ''}, scan page {row['leaf']}",
                    'content': row['text'] or item['snippet'][:240], 'author': item['creator'][:80],
                    'publishedDate': str(year or ''), 'img_src': row['full'], 'thumbnail_src': row['thumb'],
                    'url': f"https://archive.org/details/{item['identifier']}/page/leaf{row['leaf']}",
                    'resolution': f"{row['w']}x{row['h']}" if row['w'] and row['h'] else ''})
    info['pages'] = len(out)
    return out, info


def cached_candidates(q, era, items, pages_per_item, left, ttl):
    """The same question is not sent twice within ttl (answers with pages only)."""
    key = hashlib.sha1(json.dumps(['t2', q, str(era), items, pages_per_item]).encode()).hexdigest()[:20]
    path = C.cache_dir('search') / f'text_{key}.json'
    hit = C.read_json(path)
    if hit and time.time() - float(hit.get('t') or 0) < ttl:
        return hit['rows'], dict(hit['info'], cached=True)
    rows, info = candidates(q, era, items, pages_per_item, left)
    if rows:
        C.write_json(path, {'t': time.time(), 'q': q, 'rows': rows, 'info': info})
    return rows, info


def shot_queries(shot, queries, most=4, own=False):
    """What to ask the full-text search for a document shot. From the plan: the words it says are printed on the
    document (doc_quote) as one phrase, then its document query, then the round's queries. `own` = the round's
    queries were written by the judge for this round: they go first."""
    quote = re.sub(r'\s+', ' ', str(shot.get('doc_quote') or '')).strip().strip('"')
    plan = ([f'"{quote}"'] if quote else []) + [shot.get('doc_query')]
    out, forms = [], []
    for q in (list(queries or []) + plan) if own else (plan + list(queries or [])):
        q = re.sub(r'\s+', ' ', str(q or '')).strip()
        form = (relax(q) or [''])[0].lower()         # two wordings that are sent as the same search count once
        if q and form not in forms:
            out.append(q)
            forms.append(form)
    return out[:most]
