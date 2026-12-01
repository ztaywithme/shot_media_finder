#!/usr/bin/env python3
"""search.py: one search round for the active shot.

  search.py --lane video                      next round, queries from the shot's search_hints
  search.py --lane image --queries "q1" "q2"  next round with your own queries (use this after a round found nothing)

Each round asks one group of engines (config/engines.yml). Results are filtered by the blocklist, duplicates are removed,
each engine keeps at most per_engine results. The answer lists `unresponsive_engines`; a suspended engine is simply
missing from this round, the next round uses other engines.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import pathlib
import re
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from smflib import common as C          # noqa: E402
from smflib import iatext               # noqa: E402
from smflib import searx                # noqa: E402
from smflib import shotstate as SS      # noqa: E402
from smflib import stills               # noqa: E402

VIDEO_WORDS = re.compile(r'\b(video|videos|footage|clip|clips|b-roll|broll)\b', re.I)


def round_groups(cfg, lane, shot):
    if lane == SS.VIDEO:
        return [{'name': f'video{n}', 'engines': g.get('engines') or [], 'api': g.get('api') or []}
                for n, g in enumerate(cfg['video']['rounds'], 1)]
    im = cfg['image']
    archive_first = set(shot.get('allowed_sources') or []) & set(im['archive_first_sources'])
    order = im['order_archive_first'] if archive_first else im['order_default']
    return [{'name': name, 'engines': im['groups'][name].get('engines') or [], 'api': im['groups'][name].get('api') or []}
            for name in order]


def entity_query(subj):
    """The subject as a search query: its first alternative ("X, or its Y" → X), no punctuation, at most 10 words,
    plus the first year of the era when the subject must be exact and does not name that year itself."""
    entity = re.split(r',?\s+or\s+', str(subj.get('entity') or '').strip(), maxsplit=1)[0]
    words = re.sub(r'[^\w\s\'&.-]', ' ', entity).split()[:10]
    year = re.search(r'\b(1[5-9]\d\d|20\d\d)s?\b', str(subj.get('era') or '')) if subj.get('exact_required') else None
    if year and year.group(1) not in ' '.join(words):
        words.append(year.group(0))
    return ' '.join(words)


def build_queries(shot, lane, n):
    subj = shot.get('subject') or {}
    hints = [str(h).strip() for h in shot.get('search_hints') or [] if str(h).strip()]
    entity = str(subj.get('entity') or '').strip()
    if lane == SS.VIDEO:
        qs = hints[:n] or ([entity_query(subj) + ' footage'] if entity else [])
    else:
        qs = [re.sub(r'\s+', ' ', VIDEO_WORDS.sub('', h)).strip() for h in hints[:max(1, n - 1)]]
        if entity:
            qs.append(entity_query(subj))
    out = []
    for q in qs:
        if q and q.lower() not in [x.lower() for x in out]:
            out.append(q[:160])
    return out[:n]


def interleave(lists):
    out, k = [], 0
    while any(k < len(x) for x in lists):
        out += [x[k] for x in lists if k < len(x)]
        k += 1
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--shot-id')
    ap.add_argument('--lane', choices=[SS.VIDEO, SS.IMAGE], required=True)
    ap.add_argument('--queries', nargs='*')
    ap.add_argument('--round', type=int)
    args = ap.parse_args()

    s = SS.load(args.shot_id)
    cfg, lane, shot = s.cfg, args.lane, s.d['shot']
    with s.step('search', lane) as st:
        L = s.d['lanes'][lane]
        groups = round_groups(cfg, lane, shot)
        L['rounds_total'] = len(groups)
        rnd = args.round or L['rounds_done'] + 1
        if rnd > len(groups):
            st.note = 'no more rounds'
            s.emit({'ok': False, 'error': 'no_more_rounds', 'rounds_total': len(groups),
                    'hint': 'Every engine group was asked. Judge what is left, switch lane, or run shot.py finish.'},
                   SS.EXIT_ERROR)
        g = groups[rnd - 1]
        lc, sx = cfg[lane], cfg['searxng']
        queries = [q.strip() for q in (args.queries or []) if q.strip()][:int(lc['queries_per_round'])] \
            or build_queries(shot, lane, int(lc['queries_per_round']))
        if not queries:
            s.emit({'ok': False, 'error': 'no_queries', 'hint': 'The shot has no search_hints; pass --queries.'}, SS.EXIT_ERROR)
        category = 'videos' if lane == SS.VIDEO else 'images'
        unresponsive, errors, cached = {}, [], 0

        def ask(q):
            t = min(float(sx['request_timeout_s']), st.left(3))
            if t < 3:
                return q, None, 'no time'
            try:
                resp = searx.cached_query(sx['url'], q, category, g['engines'], t, float(sx['cache_ttl_s']))
                if not resp.get('results') and not resp.get('unresponsive_engines') and st.left(3) > 5:
                    resp = searx.cached_query(sx['url'], q, category, None, min(t, st.left(3)), float(sx['cache_ttl_s']))
                return q, resp, None
            except Exception as e:  # noqa: BLE001
                return q, None, f'{type(e).__name__}: {e}'

        def ask_api(q):
            out = []
            for api in g['api']:
                # for a document shot the scanned-page search replaces archive.org's picture items (logos, drawings)
                if api == 'archive_org' and st.left(3) > 4 and not (lane == SS.IMAGE and text_queries):
                    try:
                        out += searx.ia_search(q, 'movies' if lane == SS.VIDEO else 'image', int(lc['per_engine']),
                                               min(15, st.left(3)))
                    except Exception as e:  # noqa: BLE001
                        errors.append(f'archive.org: {type(e).__name__}')
            return out

        # A document shot (a bill, a report, an advertisement, a newspaper page) is also searched by the words printed
        # on it: scanned pages on archive.org, in every round.
        tc = cfg['image'].get('text_search') or {}
        text_queries = (iatext.shot_queries(shot, queries, int(tc.get('queries') or 4), own=bool(args.queries))
                        if lane == SS.IMAGE and tc.get('enabled', True) and stills.is_document(shot) else [])
        text_info = []

        def ask_text(q):
            if st.left(3) < 8:
                return []
            try:
                rows, info = iatext.cached_candidates(q, (shot.get('subject') or {}).get('era'), int(tc.get('items') or 4),
                                                      int(tc.get('pages_per_item') or 2), lambda: st.left(4),
                                                      float(sx['cache_ttl_s']))
                text_info.append({k: info.get(k) for k in ('asked', 'query', 'items_found', 'pages')})
                return rows
            except Exception as e:  # noqa: BLE001
                errors.append(f'archive.org text: {type(e).__name__}')
                return []

        per_query, on_topic, off_query = [], {}, {}
        gap = float(sx.get('query_gap_s') or 0)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            text_futs = [ex.submit(ask_text, q) for q in text_queries]
            api_futs = [ex.submit(ask_api, q) for q in queries] if g['api'] else []
            # One query after the other: three at once reach each engine as a burst, and engines answer a burst
            # with a rate limit that SearXNG turns into an hour-long suspension.
            for n, query in enumerate(queries if g['engines'] else []):
                if n and gap and st.left(3) > gap + 5:
                    time.sleep(gap)
                q, resp, err = ask(query)
                if err:
                    errors.append(f'{q[:40]}: {err}')
                    continue
                cached += 1 if resp.get('_cached') else 0
                rows, share, off = searx.split_off_query(resp.get('results') or [], q)
                per_query.append(rows)
                for eng, (hits, total) in share.items():
                    have = on_topic.setdefault(eng, [0, 0])
                    have[0], have[1] = have[0] + hits, have[1] + total
                for eng in off:
                    off_query[eng] = off_query.get(eng, 0) + share[eng][1]
                for item in resp.get('unresponsive_engines') or []:
                    name, why = (item + [''])[:2] if isinstance(item, list) else (str(item), '')
                    unresponsive[str(name)] = str(why)
            for f in api_futs:
                per_query.append(f.result())
            per_query = [f.result() for f in text_futs] + per_query      # scanned pages are read first

        if g['engines'] and not per_query and errors:
            st.note = 'searxng unreachable'
            s.emit({'ok': False, 'error': 'searxng_down', 'detail': C.scrub('; '.join(errors))[:300],
                    'hint': 'Run doctor.py preflight (it restarts SearXNG), then search again.'}, SS.EXIT_ERROR)

        seen = set(s.d.get('seen_keys') or [])
        limits = ({'max_duration_s': cfg['video']['max_duration_s']} if lane == SS.VIDEO
                  else {'min_short': cfg['image']['min_short']})
        kept, count, dropped = searx.process(
            interleave(per_query), lane, int(lc['per_engine']), cfg['blocklist'], s.d.get('exclude_media'), seen,
            allowed_hosts=cfg['video']['allowed_hosts'] if lane == SS.VIDEO else None,
            shot_dur=(shot.get('dur') or shot.get('target_s')) if lane == SS.VIDEO else None, limits=limits)
        if lane == SS.VIDEO:
            kept = searx.rank_videos(kept, searx.tokens((shot.get('subject') or {}).get('entity'), shot.get('shot_idea'),
                                                        *queries))
        ids = [s.new_cand(lane, round=rnd, **c) for c in kept]
        s.d['seen_keys'] = sorted(seen)
        L['rounds_done'] = max(L['rounds_done'], rnd)
        L.setdefault('queries', []).append({'round': rnd, 'group': g['name'], 'queries': queries})
        L['unresponsive'] = sorted(set(L.get('unresponsive') or []) | set(unresponsive))
        if lane == SS.VIDEO:
            L['order'] = list(L.get('order') or []) + ids
        st.note = f'round {rnd}: {len(ids)} new'

        if off_query:
            dropped['off_query_engine'] = sum(off_query.values())
        L['off_query'] = sorted(set(L.get('off_query') or []) | set(off_query))
        out = {'ok': True, 'lane': lane, 'round': rnd, 'rounds_total': len(groups), 'group': g['name'],
               'engines': g['engines'] + g['api'] + ([iatext.ENGINE] if text_queries else []), 'queries': queries,
               'new_candidates': len(ids),
               'kept_per_engine': count, 'dropped': dropped, 'unresponsive_engines': unresponsive,
               # per engine: [results showing a word of their query, results]; an engine far below its
               # neighbours answered something else
               'on_topic': {e: f'{h}/{t}' for e, (h, t) in on_topic.items()},
               'off_query_engines': sorted(off_query) or None,
               # document shots: what the full-text search of scanned pages was asked, the form that answered
               # (null = nothing did) and how many items and pages it gave
               'text_search': text_info or None,
               'errors': [C.scrub(e)[:160] for e in errors] or None, 'served_from_cache': cached or None}
        if lane == SS.VIDEO:
            top = int(cfg['video']['deep_read_max'])
            out['candidates'] = [{'id': cid, 'title': c['title'][:90], 'author': c.get('author'), 'length_s': c.get('length_s'),
                                  'host': c['host'], 'engines': c['engines']}
                                 for cid, c in ((i, s.d['cands'][i]) for i in ids[:16])]
            out['next'] = (f'video_meta.py --cand {" ".join(ids[:2])}  (read at most {top} videos per shot)' if ids
                           else 'search.py --lane video (next round, with --queries) or go to the image lane')
        else:
            out['next'] = 'image_thumbs.py' if ids else 'search.py --lane image (next round, with --queries) or shot.py finish'
        s.emit(out)


if __name__ == '__main__':
    main()
