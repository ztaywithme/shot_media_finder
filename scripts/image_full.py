#!/usr/bin/env python3
"""image_full.py: download the original of shortlisted images and measure them.

  image_full.py                      the shortlisted images, best first (up to image.confirm_top)
  image_full.py --cand i03 i07

Measured gates (no opinion involved): short side, document size, real detail (an upscaled picture carries less than
its pixel size says), and that the original is the same picture as the thumbnail you chose. A picture that fails is
blocked for this shot. For each picture that passes you get a 1280 px view to read, then judge with --stage full.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import io
import pathlib
import re
import sys
import urllib.error
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from smflib import common as C          # noqa: E402
from smflib import searx                # noqa: E402
from smflib import sheets               # noqa: E402
from smflib import shotstate as SS      # noqa: E402
from smflib import stills               # noqa: E402
from smflib import wikimedia as WM      # noqa: E402

OG = (re.compile(r'<meta[^>]+property=["\']og:image(?::secure_url)?["\'][^>]+content=["\']([^"\']+)', re.I),
      re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image', re.I))
EXT = {'JPEG': '.jpg', 'PNG': '.png'}


class NotAPicture(ValueError):
    pass


def what_came(raw, ctype):
    """Words for bytes that are no readable picture: a web page (hotlink protection), an unsupported format, …"""
    head = raw[:64].lstrip().lower()
    if head.startswith((b'<!doctype', b'<html', b'<?xml', b'<head', b'<body')):
        kind = 'a web page'
    elif raw[4:12] in (b'ftypavif', b'ftypavis'):
        kind = 'an AVIF picture, which this Pillow cannot read'
    elif raw[4:12] in (b'ftypheic', b'ftypheix', b'ftypmif1'):
        kind = 'a HEIC picture, which Pillow cannot read'
    elif not raw:
        kind = 'nothing'
    else:
        kind = 'data that is no known picture format'
    return f"the server sent {kind} ({(ctype or 'no content type').split(';')[0]}, {len(raw)} bytes)"


def open_image(raw, ctype=''):
    from PIL import Image, UnidentifiedImageError
    try:
        pic = Image.open(io.BytesIO(raw))
        pic.load()
    except UnidentifiedImageError:
        raise NotAPicture(what_came(raw, ctype)) from None
    return pic


def og_image(page, timeout):
    raw, final, _ct = C.http_get(page, timeout=timeout, max_bytes=2_000_000)
    html = raw.decode('utf-8', 'replace')
    for pat in OG:
        m = pat.search(html)
        if m:
            return urllib.parse.urljoin(final, m.group(1).replace('&amp;', '&'))
    return None


def fetch_wikimedia(c, cfg, left):
    """A picture on Wikimedia's servers: the addresses of wikimedia.full_addresses(), best first (the original, or the
    widest size Wikimedia renders when the original is wider than that). Its page's og:image is not tried: that is a
    1200 px copy. → like fetch()."""
    im = cfg['image']
    said = []
    for url, note in WM.full_addresses(c, cfg):
        if left() < 4:
            said.append('no time')
            break
        try:
            raw, _u, ct = C.http_get(url, timeout=min(25, max(2, left())), max_bytes=int(im['max_bytes']),
                                     patience=min(float(cfg['wikimedia'].get('wait_max_s', 10)), max(0.0, left() - 12)))
            return raw, open_image(raw, ct), note
        except NotAPicture as e:
            said.append(f'{note}: {e}'[:120])
        except WM.Refused as e:
            said.append(str(e))
            break                                    # Wikimedia is not to be asked now: no other size either
        except urllib.error.HTTPError as e:
            said.append(f'{note}: HTTP {e.code}')
            if e.code == 429:
                break
        except Exception as e:  # noqa: BLE001
            said.append(f'{note}: {type(e).__name__}: {e}'[:120])
    return None, None, '; '.join(said)[:240] or 'no address'


def fetch(c, cfg, left):
    """→ (raw bytes, PIL image, source note) or (None, None, error)."""
    im = cfg['image']
    src = c.get('img_src') or ''
    if src.startswith('http') and WM.ours(src, cfg):
        return fetch_wikimedia(c, cfg, left)
    try:
        if src.startswith('ia:'):
            src = searx.ia_best_image(src[3:], int(im['max_bytes']), min(15, max(2, left())))
            if not src:
                return None, None, 'archive.org item has no original JPEG/PNG'
        raw, _u, ct = C.http_get(src, timeout=min(25, max(2, left())), max_bytes=int(im['max_bytes']),
                                 headers={'Referer': c.get('page_url') or ''})
        return raw, open_image(raw, ct), 'img_src'
    except NotAPicture as e:
        first = str(e)[:140]
    except Exception as e:  # noqa: BLE001
        first = f'{type(e).__name__}: {e}'[:120]
    page = c.get('page_url') or ''
    if page.startswith('http') and left() > 6:
        try:
            og = og_image(page, min(10, max(2, left())))
            if og:
                raw, _u, ct = C.http_get(og, timeout=min(20, max(2, left())), max_bytes=int(im['max_bytes']),
                                         headers={'Referer': page})
                return raw, open_image(raw, ct), 'og:image'
            first += '; its page names no og:image'
        except NotAPicture as e:
            first += f'; og:image: {e}'[:120]
        except Exception as e:  # noqa: BLE001
            first += f'; its page: {type(e).__name__}'
    return None, None, first[:240]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--shot-id')
    ap.add_argument('--cand', nargs='*')
    args = ap.parse_args()

    s = SS.load(args.shot_id)
    cfg, shot = s.cfg, s.d['shot']
    im = cfg['image']
    with s.step('image_full', SS.IMAGE) as st:
        from PIL import Image
        top = int(im['confirm_top'])
        if args.cand:
            todo = [s.cand(cid) for cid in args.cand][:top]
        else:
            todo = sorted(s.cands(SS.IMAGE, 'shortlisted'), key=lambda c: c.get('rank', 99))[:top]
        todo = [c for c in todo if c.get('state') in ('shortlisted', 'thumbed', 'reserve')]
        if not todo:
            s.emit({'ok': False, 'error': 'nothing_to_confirm',
                    'hint': 'shot.py shortlist --lane image --keep … first (blocked or judged pictures are not fetched again).'},
                   SS.EXIT_ERROR)
        idir = s.sub('images')
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            got = list(ex.map(lambda c: (c,) + fetch(c, cfg, lambda: st.left(6)), todo))
        doc = stills.is_document(shot)
        out = []
        for c, raw, pic, note in got:
            row = {'id': c['cand_id']}
            if pic is None:
                c.update(state='blocked', reject_reason=f'download_failed: {note}')
                row.update(ok=False, reject_reason=c['reject_reason'])
                out.append(row)
                continue
            w, h = pic.size
            why = stills.native_reject(shot, w, h, cfg)
            if not why and c.get('dhash') is not None:
                dist = sheets.hamming(sheets.dhash(pic), c['dhash'])
                if dist > int(im['same_image_hamming']):
                    why = f'FULL_IMAGE_DIFFERS_FROM_THUMBNAIL:{dist}'
            rgb = pic.convert('RGB')
            fmt = (pic.format or '').upper()
            path = idir / f"{c['cand_id']}{EXT.get(fmt, '.jpg')}"
            if fmt in EXT:
                path.write_bytes(raw)                       # the original bytes, untouched
            else:
                rgb.save(path, 'JPEG', quality=95)          # WebP / GIF / TIFF … → JPEG the editor can open
            info = {}
            if not why:
                try:
                    info = stills.effective(path, float(im['eff_keep']))
                    why = stills.effective_reject(info, cfg)
                except Exception as e:  # noqa: BLE001
                    info = {'error': f'{type(e).__name__}'}
            row.update(width=w, height=h, eff_short=info.get('eff_short'), up_factor=info.get('up_factor'), fetched_from=note)
            if why:
                c.update(state='blocked', reject_reason=why, width=w, height=h, eff_short=info.get('eff_short'))
                path.unlink(missing_ok=True)
                row.update(ok=False, reject_reason=why)
            else:
                view = idir / f"{c['cand_id']}_view.jpg"
                small = rgb.copy()
                small.thumbnail((1280, 1280), Image.LANCZOS)
                small.save(view, 'JPEG', quality=88)
                c.update(state='full', file=str(path), view=str(view), width=w, height=h, eff_short=info.get('eff_short'),
                         up_factor=info.get('up_factor'), is_document=doc, fetched_from=note)
                row.update(ok=True, view=str(view))
            out.append(row)
        passed = [r['id'] for r in out if r.get('ok')]
        reserve = [c['cand_id'] for c in s.cands(SS.IMAGE, 'reserve')]
        st.note = f'{len(passed)}/{len(out)} passed'
        if passed:
            nxt = (f'Read each view, then: shot.py judge --cand {passed[0]} --stage full --nf … --fi … --eq … --tf … '
                   '--usable-as … --crop169 yes|no' + (' --text-readable yes|no' if doc else '') + ' --obs "what is seen"')
        elif reserve:
            nxt = ('None passed. Before a new search round, shortlist the next best from the reserve: '
                   'shot.py shortlist --lane image --keep ' + ','.join(reserve[:top]))
        else:
            nxt = 'None passed. search.py --lane image for the next round, or shot.py finish.'
        s.emit({'ok': True, 'images': out, 'passed': passed, 'document_shot': doc or None, 'reserve': reserve or None,
                'next': nxt})


if __name__ == '__main__':
    main()
