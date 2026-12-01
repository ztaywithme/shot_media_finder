"""Labelled contact sheets (many frames or thumbnails in one picture) and a small perceptual hash."""
from __future__ import annotations

import pathlib

LABEL_H = 22


def _font(size=15):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size=size)
    except (TypeError, OSError):    # Pillow < 10.1, or a build without FreeType
        return ImageFont.load_default()


def _open(item):
    from PIL import Image
    if item is None:
        return None
    if isinstance(item, (str, pathlib.Path)):
        try:
            return Image.open(item).convert('RGB')
        except Exception:  # noqa: BLE001
            return None
    return item.convert('RGB')


def contact_sheet(cells, out_path, cols, cell=(320, 180)):
    """cells: [(image | path | None, label, flagged)] → out_path (JPEG).
    Each picture is fitted into its cell without cropping; a flagged cell gets a red border."""
    from PIL import Image, ImageDraw
    cw, ch = cell
    rows = (len(cells) + cols - 1) // cols
    sheet = Image.new('RGB', (cols * cw, rows * (ch + LABEL_H)), (18, 18, 18))
    draw = ImageDraw.Draw(sheet)
    font = _font()
    for k, (item, label, flagged) in enumerate(cells):
        x, y = (k % cols) * cw, (k // cols) * (ch + LABEL_H)
        im = _open(item)
        if im is not None:
            im.thumbnail((cw - 4, ch - 4))
            sheet.paste(im, (x + (cw - im.size[0]) // 2, y + (ch - im.size[1]) // 2))
        else:
            draw.text((x + 8, y + ch // 2 - 8), 'missing', fill=(150, 150, 150), font=font)
        if flagged:
            draw.rectangle((x, y, x + cw - 1, y + ch - 1), outline=(230, 40, 40), width=4)
        draw.rectangle((x, y + ch, x + cw - 1, y + ch + LABEL_H - 1), fill=(0, 0, 0))
        draw.text((x + 5, y + ch + 2), str(label)[:46], fill=(255, 255, 255), font=font)
    out_path = pathlib.Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, 'JPEG', quality=85)
    return str(out_path)


def sheets(cells, out_stem, cols, per_sheet, cell=(320, 180)):
    """Split cells over several sheets → [paths]. out_stem without extension."""
    paths = []
    for n, k in enumerate(range(0, len(cells), per_sheet), 1):
        paths.append(contact_sheet(cells[k:k + per_sheet], f'{out_stem}_{n}.jpg', cols, cell))
    return paths


def dhash(im, size=8):
    """64-bit difference hash: the same picture at another size or compression gives (almost) the same number."""
    from PIL import Image
    g = im.convert('L').resize((size + 1, size), Image.LANCZOS)
    px = list(g.getdata())
    bits = 0
    for r in range(size):
        for c in range(size):
            bits = (bits << 1) | (1 if px[r * (size + 1) + c] > px[r * (size + 1) + c + 1] else 0)
    return bits


def hamming(a, b):
    return bin(int(a) ^ int(b)).count('1')
