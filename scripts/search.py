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

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from smflib import common as C          # noqa: E402
from smflib import searx                # noqa: E402
from smflib import shotstate as SS      # noqa: E402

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


def build_queries(shot, lane, n):
    subj = shot.get('subject') or {}
    hints = [str(h).strip() for h in shot.get('search_hints') or [] if str(h).strip()]
    entity = str(subj.get('entity') or '').strip()
    if lane == SS.VIDEO:
        qs = hints[:n] or ([entity + ' footage'] if entity else [])
    else:
        qs = [re.sub(r'\s+', ' ', VIDEO_WORDS.sub('', h)).strip() for h in hints[:max(1, n - 1)]]
        if entity:
            era = str(subj.get('era') or '').split('-')[0] if subj.get('exact_required') else ''
            qs.append(f'{entity} {era}'.strip())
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
                if api == 'archive_org' and st.left(3) > 4:
                    try:
                        out += searx.ia_search(q, 'movies' if lane == SS.VIDEO else 'image', int(lc['per_engine']),
                                               min(15, st.left(3)))
                    except Exception as e:  # noqa: BLE001
                        errors.append(f'archive.org: {type(e).__name__}')
            return out

        per_query = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            futs = [ex.submit(ask, q) for q in queries] if g['engines'] else []
            api_futs = [ex.submit(ask_api, q) for q in queries] if g['api'] else []
            for f in futs:
                q, resp, err = f.result()
                if err:
                    errors.append(f'{q[:40]}: {err}')
                    continue
                cached += 1 if resp.get('_cached') else 0
                per_query.append(resp.get('results') or [])
                for item in resp.get('unresponsive_engines') or []:
                    name, why = (item + [''])[:2] if isinstance(item, list) else (str(item), '')
                    unresponsive[str(name)] = str(why)
            for f in api_futs:
                per_query.append(f.result())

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

        out = {'ok': True, 'lane': lane, 'round': rnd, 'rounds_total': len(groups), 'group': g['name'],
               'engines': g['engines'] + g['api'], 'queries': queries, 'new_candidates': len(ids),
               'kept_per_engine': count, 'dropped': dropped, 'unresponsive_engines': unresponsive,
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
