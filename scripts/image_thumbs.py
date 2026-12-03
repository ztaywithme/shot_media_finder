#!/usr/bin/env python3
"""image_thumbs.py: download the thumbnails of the new image candidates and lay them out on labelled sheets.

  image_thumbs.py

The same picture found by several engines is kept once (compared by picture content, not by URL). Read the sheets,
then: shot.py shortlist --lane image --keep i03,i07,…  (best first, up to image.confirm_top) [--reject i01:CODE,…]
"""
from __future__ import annotations

import argparse
import concurrent.futures
import io
import pathlib
import sys
import threading
import time
import urllib.error
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from smflib import common as C          # noqa: E402
from smflib import iatext               # noqa: E402
from smflib import sheets               # noqa: E402
from smflib import shotstate as SS      # noqa: E402
from smflib import stills               # noqa: E402
from smflib import wikimedia as WM      # noqa: E402


def scanned(c):
    return c.get('engine') == iatext.ENGINE


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--shot-id')
    ap.add_argument('--max', type=int)
    args = ap.parse_args()

    s = SS.load(args.shot_id)
    cfg = s.cfg
    im = cfg['image']
    with s.step('image_thumbs', SS.IMAGE) as st:
        from PIL import Image
        batch = s.cands(SS.IMAGE, 'new')[:args.max or int(im['read_max'][s.d['tier']])]
        if not batch:
            reserve = [c['cand_id'] for c in s.cands(SS.IMAGE, 'reserve')]
            s.emit({'ok': False, 'error': 'no_new_images', 'reserve': reserve,
                    'hint': ('Shortlist more from the reserve (shot.py shortlist --keep …), or ' if reserve else '')
                            + 'search.py --lane image for the next round.'}, SS.EXIT_ERROR)
        tdir = s.sub('images', 'thumbs')
        # A few requests at a time to one host, and a host that answers "too many requests" (429) is left alone for the
        # rest of this step. Why a thumbnail did not come is kept: in a real shot all 29 pictures of the archive
        # engines failed here with nothing said of why.
        # Wikimedia's hosts are asked by name and count as one host: its limit is for all of them together, and the
        # pause it asks for is kept by the whole machine (smflib/wikimedia.py).
        gates, refused, guard = {}, {}, threading.Lock()
        wm = cfg.get('wikimedia') or {}

        def fetch(url, c, patience=0.0):
            raw, _u, _ct = C.http_get(url, timeout=min(10, max(2, st.left(4))), max_bytes=4_000_000,
                                      headers={'Referer': c.get('page_url') or ''}, patience=patience)
            pic = Image.open(io.BytesIO(raw))
            pic.load()
            return pic.convert('RGB')

        def get(c):
            """→ (candidate, picture | None, why there is none | None)"""
            url = c.get('thumbnail_src') or (c['img_src'] if str(c.get('img_src', '')).startswith('http') else None)
            if not url:
                return c, None, 'no thumbnail address'
            ours = WM.ours(url, cfg)
            if ours:
                url = WM.thumb_address(url, cfg)     # a size Wikimedia renders, never an original in its place
                key, most, wait_max = 'wikimedia', int(wm.get('at_once', 2)), float(wm.get('wait_max_s', 10))
            else:
                key, most, wait_max = urllib.parse.urlsplit(url).netloc.lower(), 4, 3.0
            with guard:
                gate = gates.setdefault(key, threading.Semaphore(most))
            with gate:
                patience = 0.0
                for attempt in (1, 2):
                    if key in refused:
                        return c, None, refused[key]
                    if st.left() < 4:
                        return c, None, 'no time'
                    try:
                        return c, fetch(url, c, patience), None
                    except urllib.error.HTTPError as e:
                        why = f'HTTP {e.code}'
                        if e.code != 429:
                            return c, None, why
                        # the host names its delay: a short one is waited out once, a longer one ends the asking
                        try:
                            delay = float(e.headers.get('Retry-After') or 99)
                        except (TypeError, ValueError):
                            delay = 99.0
                        if attempt == 1 and delay <= wait_max and st.left() > delay + 6:
                            if ours:
                                patience = delay + 1  # the next request waits out the pause the machine keeps
                            else:
                                time.sleep(delay)
                            continue
                        refused[key] = f'{why}, host not asked again'
                        return c, None, why
                    except WM.Refused as e:
                        # no contact is set, or another request of this machine was told to wait
                        left = WM.paused()
                        if attempt == 1 and 0 < left <= wait_max and st.left() > left + 6:
                            patience = left + 1
                            continue
                        refused[key] = str(e)
                        return c, None, str(e)
                    except Exception as e:  # noqa: BLE001
                        return c, None, type(e).__name__
                return c, None, 'no answer'

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            got = list(ex.map(get, batch))

        known = [(c['cand_id'], c['dhash']) for c in s.cands(SS.IMAGE)
                 if c.get('dhash') is not None and c.get('state') not in ('new', 'rejected')]
        cells, table, failed, dups, used, failed_why = [], [], 0, 0, 0, {}
        for c, pic, why in got:
            if pic is None:
                c.update(state='rejected', reject_reason=f'thumbnail_failed:{why}')
                failed += 1
                url = c.get('thumbnail_src') or c.get('img_src') or ''
                line = f"{urllib.parse.urlsplit(str(url)).netloc.lower() or '?'}: {why}"
                failed_why[line] = failed_why.get(line, 0) + 1
                continue
            h = sheets.dhash(pic)
            # a picture another shot of the plan already has is not laid out again
            other = s.used_picture(h, [c.get('url'), c.get('img_src')], int(im['thumb_dup_hamming']))
            if other:
                c.update(state='rejected', reject_reason=f'used_in_shot:{other}', dhash=h)
                used += 1
                continue
            twin = next((cid for cid, kh in known if sheets.hamming(h, kh) <= int(im['thumb_dup_hamming'])), None)
            if twin:
                c.update(state='rejected', reject_reason=f'duplicate_of:{twin}', dhash=h)
                dups += 1
                continue
            known.append((c['cand_id'], h))
            path = tdir / f"{c['cand_id']}.jpg"
            small = pic.copy()
            small.thumbnail((480, 480))
            small.save(path, 'JPEG', quality=88)
            c.update(state='thumbed', dhash=h, thumb=str(path))
            size = f"{c['declared_w']}x{c['declared_h']}" if c.get('declared_w') else '?'
            cells.append((small, f"{c['cand_id']}  {size}  {c.get('host', '')[:20]}", False))
            row = {'id': c['cand_id'], 'title': (c.get('title') or '')[:110 if scanned(c) else 80], 'host': c.get('host'),
                   'page': c.get('page_url'), 'declared': size, 'engine': c.get('engine')}
            if scanned(c):                           # the words of the page that answered the query
                row['text'] = (c.get('content') or '')[:200]
            table.append(row)
        if not cells:
            st.note = 'no thumbnails'
            s.emit({'ok': False, 'error': 'no_thumbnails', 'failed': failed, 'failed_why': failed_why or None,
                    'duplicates': dups, 'used_in_other_shots': used or None,
                    'hint': 'search.py --lane image for the next round.'}, SS.EXIT_ERROR)
        n = len(list(s.sub('sheets').glob('thumbs_*_1.jpg'))) + 1
        # document pages are upright and carry text: taller cells, fewer per sheet
        layout = (4, 8, (320, 440)) if stills.is_document(s.d['shot']) else (4, 12, (320, 240))
        paths = sheets.sheets(cells, s.sub('sheets') / f'thumbs_{n}', *layout)
        st.note = f'{len(cells)} thumbnails'
        # failed_why: "<host>: <what it answered>" → how many pictures
        s.emit({'ok': True, 'sheets': paths, 'candidates': table, 'thumbnails': len(cells), 'failed': failed,
                'failed_why': failed_why or None, 'duplicates_removed': dups, 'used_in_other_shots': used or None,
                'still_unread': len(s.cands(SS.IMAGE, 'new')),
                'next': f"Read the sheets, then: shot.py shortlist --lane image --keep <best first, up to {im['confirm_top']}> "
                        '[--reject id:CODE,…]'})


if __name__ == '__main__':
    main()
