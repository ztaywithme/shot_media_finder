#!/usr/bin/env python3
"""search.py: one search round for the active shot.

  search.py --lane video                      next round, queries from the shot's search_hints
  search.py --lane image --queries "q1" "q2"  next round with your own queries (use this after a round found nothing)
  search.py --lane image --inside VOLUME --queries '"Be it enacted"'     more pages of one scanned volume, found by
  search.py --lane image --inside VOLUME --leaves 9-16                   words printed on them, or a run of its leaves

Each round asks one group of engines (config/engines.yml). Results are filtered by the blocklist, duplicates are removed,
each engine keeps at most per_engine results. The answer lists `unresponsive_engines`; a suspended engine is simply
missing from this round, the next round uses other engines.

Video lane: when the `youtube` engine gives no result for any query of its round, the same queries go to YouTube's own
search through SerpApi (video.youtube_backup, a key in <state>/serpapi_key.txt). The answer says so in `youtube_backup`.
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
from smflib import given                # noqa: E402
from smflib import iatext               # noqa: E402
from smflib import pexels               # noqa: E402
from smflib import searx                # noqa: E402
from smflib import serpapi              # noqa: E402
from smflib import shotstate as SS      # noqa: E402
from smflib import stills               # noqa: E402
from smflib import wikimedia            # noqa: E402

VIDEO_WORDS = re.compile(r'\b(video|videos|footage|clip|clips|b-roll|broll)\b', re.I)


def round_groups(cfg, lane, shot):
    # Wikimedia is asked by name or not at all (smflib/wikimedia.py): without a contact its engines are left out
    out_of_it = set() if wikimedia.agent(cfg) else set(cfg['wikimedia'].get('engines') or [])

    def engines(g):
        return [e for e in g.get('engines') or [] if e not in out_of_it]

    if lane == SS.VIDEO:
        return [{'name': f'video{n}', 'engines': engines(g), 'api': g.get('api') or []}
                for n, g in enumerate(cfg['video']['rounds'], 1)]
    im = cfg['image']
    archive_first = set(shot.get('allowed_sources') or []) & set(im['archive_first_sources'])
    order = im['order_archive_first'] if archive_first else im['order_default']
    return [{'name': name, 'engines': engines(im['groups'][name]), 'api': im['groups'][name].get('api') or []}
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


def item_queries(shot):
    """A shot that shows several things side by side names each of them in compare.items, with search hints of its
    own. → those hints in turns: the first of every item, then the second of every item, and so on (an item without
    hints gives its subject as a query). [] for a shot with fewer than two items."""
    items = [i for i in ((shot.get('compare') or {}).get('items') or []) if isinstance(i, dict)]
    if len(items) < 2:
        return []
    per = []
    for i in items:
        own = [str(h).strip() for h in i.get('search_hints') or [] if str(h).strip()]
        per.append(own or [q for q in [entity_query({'entity': i.get('subject')})] if q])
    return interleave(per)


def build_queries(shot, lane, n):
    subj = shot.get('subject') or {}
    hints = [str(h).strip() for h in shot.get('search_hints') or [] if str(h).strip()]
    entity = str(subj.get('entity') or '').strip()
    if lane == SS.VIDEO:
        qs = hints[:n] or ([entity_query(subj) + ' footage'] if entity else [])
    else:
        # A shot of several things side by side: the first hint of each of them comes first. The shot's own hints
        # may all be about the first thing (a shot of a Dolby badge next to a chrome cassette had two hints for the
        # badge first), and then a round's queries, and the first ones that go to Google Images, never ask for the
        # other. The subject as a whole is no query for such a shot: it names all of the things at once.
        mine = item_queries(shot)
        qs = [re.sub(r'\s+', ' ', VIDEO_WORDS.sub('', h)).strip() for h in (mine + hints if mine else hints[:max(1, n - 1)])]
        if entity and not mine:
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


INSIDE_HINT = ('search.py --lane image --inside VOLUME --queries \'"words printed on the page you want"\'  or  '
               '--inside VOLUME --leaves 9-16. VOLUME is an id from `volumes` or a candidate of that volume (i07).')


def look_inside(s, args):
    """More pages of one scanned volume: the leaves that hold the given words, and/or a run of leaves by number.
    It is no search round: it asks no engine and can be used at any time of the image lane."""
    cfg = s.cfg
    tc = cfg['image'].get('text_search') or {}
    with s.step('search', SS.IMAGE) as st:
        name = str(args.inside).strip()
        if name in s.d['cands']:                     # a candidate stands for the volume it was cut from
            vol = iatext.parse_volume(s.d['cands'][name].get('key')) \
                if str(s.d['cands'][name].get('key') or '').startswith('iapage:') else None
        else:
            vol = None if re.fullmatch(r'[iv]\d{1,3}', name) else iatext.parse_volume(name)
        queries = [q.strip() for q in (args.queries or []) if q.strip()][:int(tc.get('inside_queries') or 4)]
        leaves = iatext.parse_leaves(args.leaves, int(tc.get('inside_leaves') or 16))
        if not vol or not (queries or leaves):
            st.note = 'inside: nothing to ask'
            s.emit({'ok': False, 'error': 'inside_needs_words_or_leaves' if vol else 'unknown_volume',
                    'hint': INSIDE_HINT}, SS.EXIT_ERROR)
        item = {'identifier': vol[0], 'doc': vol[1]}
        try:
            about = iatext.volume(vol[0], min(12, max(3, st.left(3))))
        except Exception as e:  # noqa: BLE001
            st.note = 'inside: volume unreadable'
            s.emit({'ok': False, 'error': 'volume_unreadable', 'detail': f'{type(e).__name__}: {C.scrub(str(e))[:160]}',
                    'hint': 'archive.org did not answer for this volume. Try once more, or go on with search.py.'},
                   SS.EXIT_ERROR)
        if not about.get('server') or not about.get('dir'):
            st.note = 'inside: unknown volume'
            s.emit({'ok': False, 'error': 'unknown_volume', 'volume': vol[0], 'hint': INSIDE_HINT}, SS.EXIT_ERROR)
        item.update(title=about['title'], year=about['year'], creator=about['creator'])
        rows, asked, errors = [], [], []
        for q in queries:
            if st.left(3) < 5:
                errors.append(f'{q[:40]}: no time')
                continue
            try:
                found = iatext.pages(item, q, int(tc.get('inside_pages') or 8), timeout=min(12, st.left(3)))
            except Exception as e:  # noqa: BLE001
                errors.append(f'{q[:40]}: {type(e).__name__}')
                continue
            asked.append({'query': q, 'leaves': [r['leaf'] for r in found]})
            rows += found
        if leaves:
            rows += iatext.leaf_run(item, leaves, timeout=min(12, max(3, st.left(3))))
        seen = set(s.d.get('seen_keys') or [])
        kept, _count, dropped = searx.process(iatext.as_candidates(item, rows), SS.IMAGE, max(1, len(rows)), cfg['blocklist'],
                                              s.d.get('exclude_media'), seen, limits={'min_short': cfg['image']['min_short']})
        L = s.d['lanes'][SS.IMAGE]
        ids = [s.new_cand(SS.IMAGE, round=L['rounds_done'], inside=True, **c) for c in kept]
        s.d['seen_keys'] = sorted(seen)
        L.setdefault('queries', []).append({'round': L['rounds_done'], 'group': 'inside ' + iatext.volume_id(item),
                                            'queries': queries + ([f'leaves {args.leaves}'] if leaves else [])})
        st.note = f'inside {vol[0]}: {len(ids)} new'
        out = {'ok': True, 'lane': SS.IMAGE, 'inside': iatext.volume_id(item), 'title': about['title'][:110],
               'year': about['year'], 'asked': asked or None, 'leaves': leaves or None, 'new_candidates': len(ids),
               'already_offered': dropped.get('duplicate') or None, 'errors': errors or None}
        if ids:
            out['next'] = 'image_thumbs.py'
        elif dropped.get('duplicate'):
            out['next'] = 'Every one of these pages was offered before. Ask for other words or other leaves.'
        else:
            out['hint'] = ('No leaf of this volume holds these words. Large headings are often misread by OCR (a bill number, '
                           'a title): ask for words of the running text of the page you want, or page through with --leaves.')
        s.emit(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--shot-id')
    ap.add_argument('--lane', choices=[SS.VIDEO, SS.IMAGE], required=True)
    ap.add_argument('--queries', nargs='*')
    ap.add_argument('--round', type=int)
    ap.add_argument('--inside', help='image lane: a scanned volume of archive.org (an id from `volumes`, or a candidate of it)')
    ap.add_argument('--leaves', help='with --inside: leaves to lay out, for example 9-16')
    args = ap.parse_args()

    s = SS.load(args.shot_id)
    cfg, lane, shot = s.cfg, args.lane, s.d['shot']
    if s.d.get('given'):
        # the request brought the candidates of this shot (shot.py begin --given): nothing is searched for it
        s.emit({'ok': False, 'error': 'candidates_were_given',
                'hint': 'This shot looks only at the candidates of its request; nothing is searched for it and no '
                        'other lane runs. ' + given.go_on(s)}, SS.EXIT_ERROR)
    if args.inside or args.leaves:
        if lane != SS.IMAGE or not args.inside:
            s.emit({'ok': False, 'error': 'unknown_volume', 'hint': INSIDE_HINT}, SS.EXIT_ERROR)
        return look_inside(s, args)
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
        # a bill, an act: every volume found is also searched for the words such a document opens with
        starts = iatext.start_words(shot, tc) if text_queries else []
        text_info, volumes = [], {}

        def ask_text(q):
            if st.left(3) < 8:
                return []
            try:
                rows, info = iatext.cached_candidates(q, (shot.get('subject') or {}).get('era'), int(tc.get('items') or 4),
                                                      int(tc.get('pages_per_item') or 2), lambda: st.left(4),
                                                      float(sx['cache_ttl_s']), starts, int(tc.get('start_pages') or 3),
                                                      int(tc.get('start_max_leaves') or 12))
                text_info.append({k: info.get(k) for k in ('asked', 'query', 'items_found', 'pages')})
                for v in info.get('volumes') or []:
                    have = volumes.setdefault(v['id'], dict(v, pages=0, starts=0))
                    have['pages'] = max(have['pages'], v.get('pages') or 0)
                    have['starts'] = max(have['starts'], v.get('starts') or 0)
                return rows
            except Exception as e:  # noqa: BLE001
                errors.append(f'archive.org text: {type(e).__name__}')
                return []

        per_query, on_topic, off_query = [], {}, {}

        def take(results, q):
            """One answer to one query → its rows without the engines that answered another question."""
            rows, share, off = searx.split_off_query(results, q)
            for eng, (hits, total) in share.items():
                have = on_topic.setdefault(eng, [0, 0])
                have[0], have[1] = have[0] + hits, have[1] + total
            for eng in off:
                off_query[eng] = off_query.get(eng, 0) + share[eng][1]
            return rows

        bc = serpapi.settings(cfg)
        answered = main_rows = 0             # SearXNG answers of this round; results of the engine the stand-in is for
        gave = set(L.get('gave') or [])      # engines that gave a result in any round of this shot
        gap = float(sx.get('query_gap_s') or 0)
        asked_rows, revived = [], None

        def ask_searxng():
            """The round's queries, one after the other → the error lines of those that got no answer."""
            nonlocal cached, answered, main_rows
            failed = []
            # One query after the other: three at once reach each engine as a burst, and engines answer a burst
            # with a rate limit that SearXNG turns into an hour-long suspension.
            for n, query in enumerate(queries if g['engines'] else []):
                if n and gap and st.left(3) > gap + 5:
                    time.sleep(gap)
                q, resp, err = ask(query)
                if err:
                    failed.append(f'{q[:40]}: {err}')
                    continue
                cached += 1 if resp.get('_cached') else 0
                answered += 1
                main_rows += sum(1 for r in resp.get('results') or []
                                 if bc['for_engine'] in (r.get('engines') or [r.get('engine')]))
                gave.update(e for r in resp.get('results') or [] for e in (r.get('engines') or [r.get('engine')]) if e)
                asked_rows.append(take(resp.get('results') or [], q))
                for item in resp.get('unresponsive_engines') or []:
                    name, why = (item + [''])[:2] if isinstance(item, list) else (str(item), '')
                    unresponsive[str(name)] = str(why)
            return failed

        # Google Images through SerpApi (image.google_images, keys in <state>/serpapi_key.txt): in the rounds of the
        # engine groups it names, the round's first queries go there as well, while SearXNG is asked. Its pictures
        # are candidates like any other (engine `serpapi.images`).
        # A query Google Images did not answer in time (`late`) is asked again in the shot's next image round,
        # whichever group that round asks: the service has the answer by then and hands it out at no cost.
        images_found, images_info = [], None
        im = serpapi.settings(cfg, 'images')
        owed = ([o for o in L.get('images_owed') or [] if time.time() - float(o.get('at') or 0) < float(im['pickup_s'])]
                if lane == SS.IMAGE and im.get('enabled', True) else [])
        mine = lane == SS.IMAGE and serpapi.images_wanted(cfg, g['name'])
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:     # no request waits for another to end
            text_futs = [ex.submit(ask_text, q) for q in text_queries]
            api_futs = [ex.submit(ask_api, q) for q in queries] if g['api'] else []
            images_fut = (ex.submit(serpapi.images, queries if mine else [], cfg, lambda: st.left(3),
                                    int(cfg['image']['min_short']), [o['q'] for o in owed])
                          if mine or owed else None)
            failed = ask_searxng()
            # SearXNG is not running (nothing listens on its port): it is started the way doctor.py preflight starts
            # it, and the round's queries are asked again. In a run of five shots it went down between two of them;
            # the fifth shot was searched without it, and its result did not say so.
            if (failed and not answered and sx.get('autostart', True) and st.left() > 40
                    and C.port_refused(sx['url'])):
                t0 = time.monotonic()
                r = C.searxng_start(cfg, min(40, st.left(20)))
                if r is not None:
                    revived = {'was': 'not running', 'started': r['rc'] == 0 and not r['timed_out'],
                               'seconds': round(time.monotonic() - t0, 1)}
                    if revived['started']:
                        failed = ask_searxng()
                    else:
                        revived['said'] = C.scrub(C.tail(r['err'] or r['out'], 160)) or None
            errors += failed
            per_query += asked_rows
            for f in api_futs:
                per_query.append(f.result())
            per_query = [f.result() for f in text_futs] + per_query      # scanned pages are read first
            if images_fut:
                images_found, images_info = images_fut.result()
                per_query += [rows for rows in (take(r, q) for q, r in images_found) if rows]

        # The `youtube` engine gave nothing in this round (it does not answer, it is suspended, its answer is empty,
        # or SearXNG itself is down): YouTube's own search through SerpApi stands in for it, with the same queries.
        backup = None
        if lane == SS.VIDEO and bc['for_engine'] in g['engines'] and not main_rows:
            eng = bc['for_engine']
            why = (f"{eng}: {unresponsive[eng] or 'no answer'}" if eng in unresponsive
                   else 'searxng does not answer' if not answered else f'{eng}: no results')
            found, backup = serpapi.backup(queries, cfg, lambda: st.left(3), why)
            per_query += [rows for rows in (take(r, q) for q, r in found) if rows]

        # `google videos` has given this shot nothing (Google refuses SearXNG's requests): in the rounds named in
        # video.google_backup.rounds, Google's web results for the round's queries on YouTube, through SerpApi, stand
        # in for it. By default that is round 2 only: the round a shot reaches when round 1 found nothing, with the
        # queries the judge rewrote, so that the account's searches go where they count.
        L['gave'] = sorted(gave)
        L['unresponsive_why'] = dict(L.get('unresponsive_why') or {}, **unresponsive)
        gb, google_backup = serpapi.settings(cfg, 'google'), None
        if (lane == SS.VIDEO and gb.get('enabled', True) and gb['for_engine'] not in gave
                and rnd in [int(x) for x in gb.get('rounds') or [rnd]]):
            eng = gb['for_engine']
            reason = L['unresponsive_why'].get(eng)
            why = (f'{eng}: {reason}' if reason else 'searxng does not answer' if g['engines'] and not answered
                   else f'{eng}: no results')
            found, google_backup = serpapi.backup(queries, cfg, lambda: st.left(3), why, kind='google')
            per_query += [rows for rows in (take(r, q) for q, r in found) if rows]

        # Stock footage: when the plan allows `stock_video` for this shot, the round's queries also go to Pexels'
        # video search (video.stock.pexels, keys in <state>/pexels_key.txt). Its clips are candidates like any other.
        stock_found, stock_info = [], None
        if lane == SS.VIDEO and pexels.wanted(shot, cfg, rnd):
            stock_found, stock_info = pexels.find(queries, cfg, lambda: st.left(3))
            per_query += [rows for rows in (take(r, q) for q, r in stock_found) if rows]

        if g['engines'] and not per_query and errors:
            st.note = 'searxng unreachable'
            s.emit({'ok': False, 'error': 'searxng_down', 'detail': C.scrub('; '.join(errors))[:300],
                    **({'start': revived} if revived else {}),       # it was not running and could not be started here
                    'hint': 'Run doctor.py preflight (it restarts SearXNG), then search again.'}, SS.EXIT_ERROR)

        seen = set(s.d.get('seen_keys') or [])
        limits = ({'max_duration_s': cfg['video']['max_duration_s']} if lane == SS.VIDEO
                  else {'min_short': cfg['image']['min_short'],
                        # the thumbnail of a video is not a picture for a shot (searx.video_thumbnail)
                        'video_hosts': cfg['image'].get('video_thumbnail_hosts') or []})
        # Pexels' pages are allowed only in a round that asked Pexels itself: its clips are files, not player pages
        hosts = list(cfg['video']['allowed_hosts']) + ([pexels.HOST] if stock_found else [])
        # of a Google Images answer `keep` pictures a query are taken, more than of a SearXNG engine
        caps = ({serpapi.ENGINE_IMAGES: int(serpapi.settings(cfg, 'images')['keep']) * len(images_found)}
                if images_found else None)
        kept, count, dropped = searx.process(
            interleave(per_query), lane, int(lc['per_engine']), cfg['blocklist'], s.d.get('exclude_media'), seen,
            allowed_hosts=hosts if lane == SS.VIDEO else None,
            shot_dur=(shot.get('dur') or shot.get('target_s')) if lane == SS.VIDEO else None, limits=limits, caps=caps)
        if lane == SS.VIDEO:
            # a video that already serves as many shots of the plan as one source may is not offered again
            offered = kept
            kept, used_up = s.without_used_up(offered)
            if used_up:
                dropped['source_used_up'] = used_up
                for c in offered:                    # kept_per_engine counts what is left
                    if c not in kept and count.get(c.get('engine')):
                        count[c['engine']] -= 1
            # the files of the stock clips, for the steps that read them; a Pexels page another engine linked to has
            # none and is not offered
            known = pexels.remember(kept, stock_found)
            stray = [c for c in kept if c.get('host') == pexels.HOST and c['key'] not in known]
            if stray:
                dropped['stock_page_without_files'] = len(stray)
                for c in stray:
                    seen.discard(c['key'])
                    if count.get(c.get('engine')):
                        count[c['engine']] -= 1
                kept = [c for c in kept if c not in stray]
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
        if backup:
            if backup.get('used'):
                backup['kept'] = count.get(serpapi.ENGINE, 0)
            L.setdefault('backup', []).append({'round': rnd, **{k: backup[k] for k in ('used', 'why', 'reason', 'searches', 'kept')
                                                               if k in backup}})
        if google_backup:
            if google_backup.get('used'):
                google_backup['kept'] = count.get(serpapi.ENGINE_GOOGLE, 0)
            L.setdefault('google_backup', []).append({'round': rnd, **{k: google_backup[k] for k in
                                                                      ('used', 'why', 'reason', 'searches', 'kept')
                                                                      if k in google_backup}})
        if stock_info:
            if stock_info.get('used'):
                stock_info['kept'] = count.get(pexels.ENGINE, 0)
            L.setdefault('stock', []).append({'round': rnd, **{k: stock_info[k] for k in
                                                              ('source', 'used', 'reason', 'searches', 'cached', 'retried',
                                                               'kept') if k in stock_info}})
        if images_info:
            if images_info.get('used'):
                images_info['kept'] = count.get(serpapi.ENGINE_IMAGES, 0)
            # what is still owed: the queries that are late now, with the time they were first asked
            first = {o['q']: o['at'] for o in owed}
            answered_now = {q for q, _r in images_found}
            waiting = list(images_info.get('late') or []) + [o['q'] for o in owed if o['q'] not in answered_now]
            L['images_owed'] = [{'q': q, 'at': first.get(q, time.time())} for q in dict.fromkeys(waiting)]
            L.setdefault('google_images', []).append({'round': rnd, **{k: images_info[k] for k in
                                                                      ('used', 'reason', 'searches', 'cached', 'kept', 'key',
                                                                       'late', 'picked_up') if k in images_info}})
        # a round SearXNG gave no answer in (and what the starting of it came to): the result says so
        searxng_note = revived or ({'was': 'no answer'} if g['engines'] and not answered and errors else None)
        if searxng_note:
            L.setdefault('searxng', []).append({'round': rnd, **{k: v for k, v in searxng_note.items() if k != 'said'}})

        if off_query:
            dropped['off_query_engine'] = sum(off_query.values())
        L['off_query'] = sorted(set(L.get('off_query') or []) | set(off_query))
        out = {'ok': True, 'lane': lane, 'round': rnd, 'rounds_total': len(groups), 'group': g['name'],
               'engines': (g['engines'] + g['api'] + ([iatext.ENGINE] if text_queries else [])
                           + ([serpapi.ENGINE] if backup and backup.get('used') else [])
                           + ([serpapi.ENGINE_GOOGLE] if google_backup and google_backup.get('used') else [])
                           + ([serpapi.ENGINE_IMAGES] if images_info and images_info.get('used') else [])
                           + ([pexels.ENGINE] if stock_info and stock_info.get('used') else [])),
               'queries': queries,
               'new_candidates': len(ids),
               'kept_per_engine': count, 'dropped': dropped, 'unresponsive_engines': unresponsive,
               # per engine: [results showing a word of their query, results]; an engine far below its
               # neighbours answered something else
               'on_topic': {e: f'{h}/{t}' for e, (h, t) in on_topic.items()},
               'off_query_engines': sorted(off_query) or None,
               # document shots: what the full-text search of scanned pages was asked, the form that answered
               # (null = nothing did) and how many items and pages it gave
               'text_search': text_info or None,
               # the scanned volumes those pages come from. `starts`: pages offered because a document of the wanted
               # kind begins on them (its opening words, `start_words`, stand there)
               'volumes': [{k: v for k, v in vol.items() if v not in (None, 0)} for vol in list(volumes.values())[:8]] or None,
               'start_words': starts or None,
               'errors': [C.scrub(e)[:160] for e in errors] or None, 'served_from_cache': cached or None}
        if not wikimedia.agent(cfg):
            out['wikimedia'] = wikimedia.NO_CONTACT   # its engines were not asked, nothing on its servers is offered
        if backup:
            # only when the `youtube` engine gave nothing: did YouTube's search through SerpApi stand in for it (`used`),
            # why it was needed (`why`) and, when it could not help, why not (`reason`)
            out['youtube_backup'] = backup
        if google_backup:
            # the same for `google videos`: Google's web results on YouTube through SerpApi, in the rounds it is set for
            out['google_backup'] = google_backup
        if stock_info:
            # a shot whose plan allows `stock_video`: what Pexels' video search gave this round (`used`, `searches`,
            # `kept`), or why it gave nothing (`reason`: no_key, rate_limit, bad_key, unreachable, …)
            out['stock'] = stock_info
        if images_info:
            # an image round of an engine group Google Images is asked in (image.google_images): what it gave
            # (`used`, `searches`, `results`, `kept`; `left_out`: pictures of the answers that were not taken, by
            # reason; `key`: with several keys, the place of the one that answered), or why it gave nothing
            # (`reason`: no_key, quota, bad_key, unreachable, no_time, late, …). `late`: queries whose answer did
            # not come in time; the next image round of the shot asks them again (`picked_up` there), at no cost
            out['google_images'] = images_info
        if searxng_note:
            # SearXNG gave this round no answer. `was: not running` → it was started here (`started`), and when that
            # worked the round's queries were asked again; `was: no answer` → it runs but did not answer in time
            out['searxng'] = searxng_note
        if lane == SS.VIDEO:
            top = s.read_max()
            out['candidates'] = [{'id': cid, 'title': c['title'][:90], 'author': c.get('author'), 'length_s': c.get('length_s'),
                                  'host': c['host'], 'engines': c['engines']}
                                 for cid, c in ((i, s.d['cands'][i]) for i in ids[:16])]
            # the number is when to search again, not when to stop: after the last round the clock ends the reading
            advice = (f'the most promising first; when {top} videos were read and nothing is ready, search the next round'
                      if rnd < len(groups) else 'the last round: read on while the clock allows, the most promising first')
            out['next'] = (f'video_meta.py --cand {" ".join(ids[:2])}  ({advice})' if ids
                           else 'search.py --lane video (next round, with --queries) or go to the image lane')
        else:
            out['next'] = 'image_thumbs.py' if ids else 'search.py --lane image (next round, with --queries) or shot.py finish'
            if volumes:
                out['more_pages_of_a_volume'] = INSIDE_HINT
        s.emit(out)


if __name__ == '__main__':
    main()
