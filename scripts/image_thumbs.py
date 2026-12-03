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

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from smflib import common as C          # noqa: E402
from smflib import iatext               # noqa: E402
from smflib import sheets               # noqa: E402
from smflib import shotstate as SS      # noqa: E402
from smflib import stills               # noqa: E402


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

        def get(c):
            url = c.get('thumbnail_src') or (c['img_src'] if str(c.get('img_src', '')).startswith('http') else None)
            if not url or st.left() < 4:
                return c, None
            try:
                raw, _u, _ct = C.http_get(url, timeout=min(10, max(2, st.left(4))), max_bytes=4_000_000,
                                          headers={'Referer': c.get('page_url') or ''})
                pic = Image.open(io.BytesIO(raw))
                pic.load()
                return c, pic.convert('RGB')
            except Exception:  # noqa: BLE001
                return c, None

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            got = list(ex.map(get, batch))

        known = [(c['cand_id'], c['dhash']) for c in s.cands(SS.IMAGE)
                 if c.get('dhash') is not None and c.get('state') not in ('new', 'rejected')]
        cells, table, failed, dups, used = [], [], 0, 0, 0
        for c, pic in got:
            if pic is None:
                c.update(state='rejected', reject_reason='thumbnail_failed')
                failed += 1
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
            s.emit({'ok': False, 'error': 'no_thumbnails', 'failed': failed, 'duplicates': dups,
                    'used_in_other_shots': used or None, 'hint': 'search.py --lane image for the next round.'}, SS.EXIT_ERROR)
        n = len(list(s.sub('sheets').glob('thumbs_*_1.jpg'))) + 1
        # document pages are upright and carry text: taller cells, fewer per sheet
        layout = (4, 8, (320, 440)) if stills.is_document(s.d['shot']) else (4, 12, (320, 240))
        paths = sheets.sheets(cells, s.sub('sheets') / f'thumbs_{n}', *layout)
        st.note = f'{len(cells)} thumbnails'
        s.emit({'ok': True, 'sheets': paths, 'candidates': table, 'thumbnails': len(cells), 'failed': failed,
                'duplicates_removed': dups, 'used_in_other_shots': used or None,
                'still_unread': len(s.cands(SS.IMAGE, 'new')),
                'next': f"Read the sheets, then: shot.py shortlist --lane image --keep <best first, up to {im['confirm_top']}> "
                        '[--reject id:CODE,…]'})


if __name__ == '__main__':
    main()
