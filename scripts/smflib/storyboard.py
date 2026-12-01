"""YouTube storyboards (the hover-preview sprites): a whole video scanned without downloading it."""
from __future__ import annotations

import concurrent.futures
import io
import math

from . import common as C

MIN_TILE_H = 85          # 160x90 tiles and larger are readable; the 48x27 and 80x45 levels are not


def step_of(f):
    return 1.0 / float(f['fps'])


def pick(formats, max_step=None):
    """The storyboard to read: tiles at least MIN_TILE_H high and (when max_step is given) at most max_step s apart.
    Bigger tiles win; same size → denser. → format dict or None."""
    ok = []
    for f in formats or []:
        if not str(f.get('format_id', '')).startswith('sb') or not f.get('fragments') or not f.get('fps'):
            continue
        if not f.get('columns') or not f.get('rows') or (f.get('height') or 0) < MIN_TILE_H:
            continue
        step = step_of(f)
        if max_step is None or step <= float(max_step) + 1e-6:
            ok.append((f.get('height') or 0, -step, f))
    return max(ok, key=lambda x: x[:2])[2] if ok else None


def plan(f, dur):
    """Every tile of the storyboard → ([{'frag', 'col', 'row', 't'}], step_s)."""
    cols, rows, step = int(f['columns']), int(f['rows']), step_of(f)
    tiles, k = [], 0
    for fi in range(len(f['fragments'])):
        for r in range(rows):
            for c in range(cols):
                t = k * step
                k += 1
                if dur and t >= float(dur):
                    continue
                tiles.append({'frag': fi, 'col': c, 'row': r, 't': round(t, 1)})
    return tiles, step


def select(tiles, step, spans=None, max_cells=72):
    """Keep the tiles inside the spans (all when none), then every k-th so that at most max_cells remain.
    → (tiles, effective step_s)"""
    if spans:
        tiles = [x for x in tiles if any(a - step / 2 <= x['t'] <= b + step / 2 for a, b in spans)]
    if len(tiles) > max_cells:
        k = int(math.ceil(len(tiles) / float(max_cells)))
        tiles, step = tiles[::k], step * k
    return tiles, step


def fetch(f, tiles, left, workers=4):
    """Download only the sprite sheets that hold the wanted tiles → [(PIL.Image, t)] in time order.
    left() → seconds still available; a sheet that fails or comes too late is skipped."""
    from PIL import Image
    w, h = int(f['width']), int(f['height'])
    need = sorted({x['frag'] for x in tiles})
    headers = f.get('http_headers') or {}

    def get(fi):
        if left() < 2:
            return fi, None
        try:
            raw, _u, _ct = C.http_get(f['fragments'][fi]['url'], timeout=min(15, max(2, left())), max_bytes=6_000_000,
                                      headers=headers)
            return fi, Image.open(io.BytesIO(raw)).convert('RGB')
        except Exception:  # noqa: BLE001
            return fi, None

    sprites = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        for fi, im in ex.map(get, need):
            sprites[fi] = im
    out = []
    for x in tiles:
        im = sprites.get(x['frag'])
        if im is None:
            continue
        box = (x['col'] * w, x['row'] * h, (x['col'] + 1) * w, (x['row'] + 1) * h)
        if box[2] > im.size[0] or box[3] > im.size[1]:
            continue
        out.append((im.crop(box), x['t']))
    return out
