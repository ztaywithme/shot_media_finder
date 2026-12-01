"""Quality gates of a still, measured on the full-size file. These are numbers, not opinions:
a picture that fails here is blocked for the shot and never offered again."""
from __future__ import annotations

DOCUMENT_TYPES = {'document', 'page', 'newspaper', 'headline', 'chart', 'map', 'table', 'advertisement', 'patent',
                  'catalogue', 'brochure'}
FACTORS = (1.25, 1.5, 2.0, 2.5, 3.0, 4.0)
MEASURE_LONG = 2000


def is_document(shot):
    return (shot.get('framing') == 'document_insert'
            or (shot.get('subject') or {}).get('entity_type') in DOCUMENT_TYPES
            or bool(shot.get('doc_quote') or shot.get('doc_query')))


def native_reject(shot, w, h, cfg):
    """Pixel size on disk → reject reason or None."""
    im = cfg['image']
    try:
        w, h = int(w or 0), int(h or 0)
    except (TypeError, ValueError):
        return 'NATIVE_RESOLUTION_UNKNOWN'
    if min(w, h) <= 0:
        return 'NATIVE_RESOLUTION_UNKNOWN'
    if min(w, h) < im['min_short']:
        return f"NATIVE_RESOLUTION_TOO_LOW:{w}x{h}:min_short={im['min_short']}"
    if is_document(shot) and (min(w, h) < im['doc_min_short'] or max(w, h) < im['doc_min_long']):
        return f"DOCUMENT_RESOLUTION_TOO_LOW:{w}x{h}:need={im['doc_min_short']}x{im['doc_min_long']}"
    return None


def _grad_energy(a):
    import numpy as np
    gx = np.diff(a, axis=1)[:-1, :]
    gy = np.diff(a, axis=0)[:, :-1]
    return float((gx * gx + gy * gy).mean())


def effective(path, keep_floor=0.85):
    """How much real detail a picture carries. For each factor f the picture is shrunk f times and enlarged back; when
    almost nothing is lost, the picture was itself an f-times upscale. → {'w','h','up_factor','eff_short','keep'}.

    Large pictures are measured on a copy whose long side is MEASURE_LONG. An upscale found on that copy is counted from
    the copy's size, not from the original's: a 4000 px picture that only holds 1000 px of detail is reported as 1000."""
    import numpy as np
    from PIL import Image
    im = Image.open(path).convert('L')
    w, h = im.size
    if max(w, h) > MEASURE_LONG:
        k = max(w, h) / MEASURE_LONG
        im = im.resize((max(8, round(w / k)), max(8, round(h / k))), Image.LANCZOS)
    mw, mh = im.size
    a = np.asarray(im, dtype=np.float32)
    e0 = _grad_energy(a)
    keep = {}
    for f in FACTORS:
        if min(mw, mh) / f < 16:
            break
        small = im.resize((max(8, round(mw / f)), max(8, round(mh / f))), Image.LANCZOS).resize((mw, mh), Image.LANCZOS)
        keep[f] = round(1 - _grad_energy(a - np.asarray(small, dtype=np.float32)) / max(e0, 1e-6), 3)
    up = max([1.0] + [f for f, v in keep.items() if v >= keep_floor])
    if e0 < 1e-3:
        up = 1.0                      # flat picture: nothing to measure
    eff_short = min(w, h) if up == 1.0 else int(round(min(mw, mh) / up))
    return {'w': w, 'h': h, 'up_factor': round(min(w, h) / max(1, eff_short), 2), 'eff_short': int(eff_short),
            'keep': {str(f): v for f, v in keep.items()}}


def effective_reject(info, cfg):
    eff = info.get('eff_short')
    if isinstance(eff, (int, float)) and eff < cfg['image']['eff_min']:
        return f"EFFECTIVE_RESOLUTION_TOO_LOW:{int(eff)}<{cfg['image']['eff_min']}:up~{info.get('up_factor')}"
    return None
