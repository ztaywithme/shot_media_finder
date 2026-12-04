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
import json
import pathlib
import re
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


# a number that is no status code, no error number and no part of an address or a decimal
NUMBER = re.compile(r'(?<!HTTP )(?<!Errno )(?<![\w.:])\d+(?![\w.:])')


class NoPicture(Exception):
    """What came for a thumbnail is no picture Pillow can read."""


def said(e):
    """An error in the words of a report: its kind and what it says. The kind alone says too little: every thumbnail
    of one engine failed on a Muse machine as "OSError", which a broken picture and a dropped line both are."""
    text = re.sub(r'\s+', ' ', C.scrub(str(e))).strip()
    return f'{type(e).__name__}: {text}'[:140] if text else type(e).__name__


def http_said(e):
    """"HTTP 424", with the reason the server's JSON answer names when it names one
    (Openverse: "Thumbnail unavailable from provider.")."""
    try:
        detail = json.loads((e.read(800) or b'').decode('utf-8', 'replace')).get('detail')
    except Exception:  # noqa: BLE001
        detail = None
    why = f'HTTP {e.code}'
    if isinstance(detail, str) and detail.strip():
        why += ': ' + re.sub(r'\s+', ' ', detail).strip()[:90]
    return why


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
        from PIL import Image, UnidentifiedImageError
        from image_full import what_came             # words for bytes that are no picture at all
        # The pictures of the latest search round come first: its queries are the judge's own, written after the sheets
        # before it. (In a real shot round 2 was searched while 36 pictures of round 1 were unread, and the next
        # sheet showed those: none of the 56 pictures the rewritten queries had found was looked at.)
        unread = sorted(s.cands(SS.IMAGE, 'new'), key=lambda c: -int(c.get('round') or 0))
        batch = unread[:args.max or int(im['read_max'][s.d['tier']])]
        if not batch:
            reserve = [c['cand_id'] for c in s.cands(SS.IMAGE, 'reserve')]
            s.emit({'ok': False, 'error': 'no_new_images', 'reserve': reserve,
                    'hint': '; or '.join(s.image_left()) or 'shot.py finish'}, SS.EXIT_ERROR)
        tdir = s.sub('images', 'thumbs')
        # A few requests at a time to one host, and a host that answers "too many requests" (429) is left alone for the
        # rest of this step. Why a thumbnail did not come is kept: in a real shot all 29 pictures of the archive
        # engines failed here with nothing said of why.
        # Wikimedia's hosts are asked by name and count as one host: its limit is for all of them together, and the
        # pause it asks for is kept by the whole machine (smflib/wikimedia.py).
        gates, refused, guard = {}, {}, threading.Lock()
        wm = cfg.get('wikimedia') or {}
        services = [str(h).strip().lower() for h in (im.get('thumb_fallback') or {}).get('hosts') or []]

        def fetch(url, c, patience=0.0):
            raw, _u, ct = C.http_get(url, timeout=min(10, max(2, st.left(4))), max_bytes=4_000_000,
                                     headers={'Referer': c.get('page_url') or ''}, patience=patience)
            try:
                pic = Image.open(io.BytesIO(raw))
                pic.load()
            except UnidentifiedImageError:
                raise NoPicture(what_came(raw, ct)) from None
            except Exception as e:  # noqa: BLE001  a picture that is cut short or broken
                kind = (ct or 'no content type').split(';')[0]
                raise NoPicture(f'{len(raw)} bytes of {kind} that Pillow cannot read ({said(e)})'[:160]) from None
            return pic.convert('RGB')

        def own_address(c, url):
            """The picture's own address, for a thumbnail that a service makes from it on demand and that did not come
            (image.thumb_fallback.hosts: Openverse). → None for any other thumbnail."""
            src = str(c.get('img_src') or '')
            u = urllib.parse.urlsplit(url)
            if not src.startswith('http') or src == url:
                return None
            return src if (u.hostname or '').lower() in services or u.netloc.lower() in services else None

        def get(c):
            """→ (candidate, picture | None, why there is none | None)"""
            url = c.get('thumbnail_src') or (c['img_src'] if str(c.get('img_src', '')).startswith('http') else None)
            if not url:
                return c, None, 'no thumbnail address'
            pic, why = ask(url, c)
            alt = own_address(c, url) if pic is None and why != 'no time' else None
            if alt:
                pic, why2 = ask(alt, c)
                if pic is not None:
                    c['thumb_from'], c['thumb_service_said'] = 'img_src', why
                    return c, pic, None
                why = f'{why}; at its own address ({urllib.parse.urlsplit(alt).netloc.lower()}): {why2}'[:260]
            return c, pic, why

        def ask(url, c):
            """One address, a few at a time per host → (picture | None, why there is none | None)"""
            c, pic, why = ask_host(url, c)
            return pic, why

        def ask_host(url, c):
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
                            return c, None, http_said(e)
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
                    except NoPicture as e:
                        return c, None, str(e)
                    except Exception as e:  # noqa: BLE001
                        return c, None, said(e)
                return c, None, 'no answer'

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            got = list(ex.map(get, batch))

        known = [(c['cand_id'], c['dhash']) for c in s.cands(SS.IMAGE)
                 if c.get('dhash') is not None and c.get('state') not in ('new', 'rejected')]
        cells, table, failed, dups, used, failed_why = [], [], 0, 0, 0, {}
        own = {'used': 0, 'because': {}}             # thumbnails taken from the picture's own address, and why
        for c, pic, why in got:
            service_said = c.pop('thumb_service_said', None)
            if pic is not None and service_said:
                own['used'] += 1
                line = (f"{urllib.parse.urlsplit(str(c.get('thumbnail_src') or '')).netloc.lower() or '?'}: "
                        f"{NUMBER.sub('#', service_said)}")
                own['because'][line] = own['because'].get(line, 0) + 1
            if pic is None:
                c.update(state='rejected', reject_reason=f'thumbnail_failed:{why}')
                failed += 1
                url = c.get('thumbnail_src') or c.get('img_src') or ''
                # counted by host and reason; the numbers of a reason (bytes, seconds) are left out of the count's
                # name so that one cause stays one line. The candidate keeps the reason as it was said.
                line = f"{urllib.parse.urlsplit(str(url)).netloc.lower() or '?'}: {NUMBER.sub('#', why)}"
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
                    'own_address': own if own['used'] else None, 'duplicates': dups, 'used_in_other_shots': used or None,
                    'still_unread': len(s.cands(SS.IMAGE, 'new')),
                    'hint': '; or '.join(s.image_left()) or 'shot.py finish'}, SS.EXIT_ERROR)
        n = len(list(s.sub('sheets').glob('thumbs_*_1.jpg'))) + 1
        # document pages are upright and carry text: taller cells, fewer per sheet
        layout = (4, 8, (320, 440)) if stills.is_document(s.d['shot']) else (4, 12, (320, 240))
        paths = sheets.sheets(cells, s.sub('sheets') / f'thumbs_{n}', *layout)
        st.note = f'{len(cells)} thumbnails'
        still = len(s.cands(SS.IMAGE, 'new'))
        # failed_why: "<host>: <what it answered>" → how many pictures. own_address: thumbnails a service did not hand
        # out and that were taken from the picture's own address instead, with what the service had answered.
        s.emit({'ok': True, 'sheets': paths, 'candidates': table, 'thumbnails': len(cells), 'failed': failed,
                'failed_why': failed_why or None, 'own_address': own if own['used'] else None,
                'duplicates_removed': dups, 'used_in_other_shots': used or None,
                'still_unread': still,
                'next': f"Read the sheets, then: shot.py shortlist --lane image --keep <best first, up to {im['confirm_top']}> "
                        '[--reject id:CODE,…]'
                        + (f'. Pictures found and not laid out yet: {still} (another image_thumbs.py shows them, no '
                           'search needed)' if still else '')})


if __name__ == '__main__':
    main()
