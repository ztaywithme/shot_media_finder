"""ffmpeg / ffprobe calls. Two threads at most: the machine has 1.5 CPUs."""
from __future__ import annotations

import json
import pathlib
import re

from . import common as C

MIN_BYTES = 10_000


def tool(name):
    return [str(x) for x in C.config()['tools'][name]]


def ok_file(p):
    return p is not None and pathlib.Path(p).exists() and pathlib.Path(p).stat().st_size > MIN_BYTES


def probe(path, timeout=15):
    """→ {'w', 'h', 'dur'} (missing keys when ffprobe cannot read the file)."""
    r = C.run(tool('ffprobe') + ['-v', 'error', '-select_streams', 'v:0', '-show_entries',
               'stream=width,height:format=duration', '-of', 'json', str(path)], timeout)
    out = {}
    try:
        j = json.loads(r['out'] or '{}')
        st = (j.get('streams') or [{}])[0]
        if st.get('width'):
            out['w'], out['h'] = int(st['width']), int(st['height'])
        if (j.get('format') or {}).get('duration'):
            out['dur'] = round(float(j['format']['duration']), 2)
    except (ValueError, TypeError, IndexError):
        pass
    return out


def frames(src, out_dir, prefix, every_s, width, timeout):
    """One frame every `every_s` seconds, scaled to `width` → sorted paths. Frame n (1-based) is at (n-1)*every_s."""
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob(f'{prefix}_*.jpg'):
        old.unlink(missing_ok=True)
    C.run(tool('ffmpeg') + ['-hide_banner', '-loglevel', 'error', '-y', '-threads', '2', '-i', str(src),
           '-vf', f'fps=1/{float(every_s):.3f},scale={int(width)}:-2', '-q:v', '4',
           str(out_dir / f'{prefix}_%04d.jpg')], timeout)
    return sorted(str(p) for p in out_dir.glob(f'{prefix}_*.jpg'))


def scene_cuts(src, threshold, timeout):
    """Times (seconds from the start of the file) where the picture changes to another take."""
    r = C.run(tool('ffmpeg') + ['-hide_banner', '-threads', '2', '-i', str(src),
               '-vf', f"select='gt(scene,{float(threshold):.2f})',showinfo", '-an', '-f', 'null', '-'], timeout)
    cuts = []
    for line in (r['err'] or '').splitlines():
        if 'Parsed_showinfo' in line:
            m = re.search(r'pts_time:([0-9.]+)', line)
            if m:
                cuts.append(round(float(m.group(1)), 2))
    return sorted(set(cuts))


def cut(src, a, b, out, timeout, crf=18):
    """Exact cut [a, b] of a local file (re-encoded H.264, no audio), written aside then renamed → path or None."""
    out = pathlib.Path(out)
    tmp = out.with_name(out.stem + '.part.mp4')
    C.run(tool('ffmpeg') + ['-hide_banner', '-loglevel', 'error', '-y', '-ss', f'{float(a):.3f}', '-i', str(src),
           '-t', f'{max(0.1, float(b) - float(a)):.3f}', '-an', '-c:v', 'libx264', '-crf', str(crf), '-preset', 'veryfast',
           '-pix_fmt', 'yuv420p', '-threads', '2', str(tmp)], timeout)
    if ok_file(tmp):
        tmp.replace(out)
        return str(out)
    tmp.unlink(missing_ok=True)
    return None


def to_mp4(src, out, timeout, crf=18):
    """Any container → H.264 mp4 without audio."""
    src = pathlib.Path(src)
    got = cut(src, 0, 36000, out, timeout, crf)
    if got:
        src.unlink(missing_ok=True)
    return got


def takes(t0, t1, cuts):
    """Continuous takes between cuts inside [t0, t1] → [[a, b, length]]."""
    edges = [t0] + [c for c in cuts if t0 < c < t1] + [t1]
    return [[round(a, 2), round(b, 2), round(b - a, 2)] for a, b in zip(edges, edges[1:]) if b - a > 0.3]
