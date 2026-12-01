#!/usr/bin/env python3
"""video_fine.py: look closely at the windows chosen on the coarse sheets.

  video_fine.py --cand v01                          the windows recorded by shot.py judge --stage coarse
  video_fine.py --cand v01 --window 120-140 --window 300-318

For each window, only that part of the video (plus a few seconds each side) is downloaded. You get sheets with one
frame per second, labelled with source seconds; a cell framed in red and marked CUT starts a new take. `takes` lists
the continuous takes with their length. Choose --in/--out inside one take and judge with --stage final.
"""
from __future__ import annotations

import argparse
import math
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from smflib import common as C          # noqa: E402
from smflib import ff                   # noqa: E402
from smflib import sheets               # noqa: E402
from smflib import shotstate as SS      # noqa: E402
from smflib import ytdlp as Y           # noqa: E402


def get_section(s, c, t0, t1, st, cfg):
    """→ (path | None, error, blocked). Order: a whole copy already on disk → range download → whole video + local cut."""
    v = cfg['video']
    out = s.sub('video') / f"{c['cand_id']}_fine_{t0:.0f}_{t1:.0f}.mp4"
    if ff.ok_file(out):
        return str(out), None, False
    have = Y.cached_full(c['key'], min_height=int(v['min_height']))
    if have:
        return ff.cut(have, t0, t1, out, min(60, st.left(3))), None, False
    path, err, blocked = Y.section(c['url'], t0, t1, v['fine_height'], out, st.left(20), cfg)
    if path or blocked:
        return path, err, blocked
    dur = float(c.get('duration_s') or 0)
    if dur and dur <= float(v['full_download_max_s']) and st.left() > 40:
        full, err2, blocked = Y.full(c['url'], c['key'], v['fine_height'], v['full_download_max_s'], st.left(15), cfg)
        if full:
            return ff.cut(full, t0, t1, out, min(60, st.left(3))), None, False
        return None, err2 or err, blocked
    return None, err, False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--shot-id')
    ap.add_argument('--cand', required=True)
    ap.add_argument('--window', action='append')
    args = ap.parse_args()

    s = SS.load(args.shot_id)
    cfg = s.cfg
    v = cfg['video']
    with s.step('video_fine', SS.VIDEO) as st:
        c = s.cand(args.cand)
        if c.get('state') in ('rejected', 'source_blocked'):
            s.emit({'ok': False, 'error': 'candidate_rejected', 'reason': c.get('reject_reason')}, SS.EXIT_ERROR)
        wins = []
        for item in args.window or []:
            a, sep, b = item.partition('-')
            try:
                if sep and float(b) > float(a):
                    wins.append([float(a), min(float(b), float(a) + float(v['window_max_s']))])
            except ValueError:
                pass
        wins = (wins or c.get('windows') or [])[:int(v['max_windows'])]
        if not wins:
            s.emit({'ok': False, 'error': 'no_windows',
                    'hint': f'First: shot.py judge --cand {args.cand} --stage coarse --windows a-b'}, SS.EXIT_ERROR)
        dur, pad = float(c.get('duration_s') or 0), float(v['window_pad_s'])
        L = s.d['lanes'][SS.VIDEO]
        done, failed = [], []
        for a, b in wins:
            t0, t1 = max(0.0, a - pad), (min(dur, b + pad) if dur else b + pad)
            if st.left() < 15:
                failed.append({'window': [a, b], 'error': 'no time left in this step'})
                continue
            path, err, blocked = get_section(s, c, t0, t1, st, cfg)
            if not path:
                if blocked:
                    L['blocked'] = True
                failed.append({'window': [a, b], 'error': 'source_blocked' if blocked else C.scrub(err or 'download failed')[:160]})
                continue
            real = ff.probe(path, min(15, st.left(2))).get('dur')
            if real:
                t1 = min(t1, t0 + real)
            every = max(1.0, math.ceil((t1 - t0) / float(v['fine_max_frames'])))
            tag = f"{c['cand_id']}_f{t0:.0f}"
            fr = ff.frames(path, s.sub('video', 'frames'), tag, every, 480, min(40, st.left(3)))
            cuts = [round(t0 + x, 2) for x in ff.scene_cuts(path, v['scene_cut_threshold'], min(40, st.left(3)))
                    if 0.3 < x < (t1 - t0) - 0.3]
            cells = []
            for n, p in enumerate(fr):
                t = t0 + n * every
                after_cut = any(t - every < x <= t for x in cuts)
                cells.append((p, f'{t:.0f}s' + ('  CUT' if after_cut else ''), after_cut))
            if not cells:
                failed.append({'window': [a, b], 'error': 'no frames could be read from the section'})
                continue
            paths = sheets.sheets(cells, s.sub('sheets') / f'{tag}_fine', 4, 12, (384, 216))
            done.append({'window': [a, b], 't0': round(t0, 2), 't1': round(t1, 2), 'file': path, 'every_s': every,
                         'cuts': cuts, 'takes': ff.takes(t0, t1, cuts), 'sheets': paths})
        if not done:
            if any(f['error'] == 'source_blocked' for f in failed) and Y.is_youtube(c['url']):
                c.update(state='source_blocked', reject_reason='YOUTUBE_BLOCKED')
            st.note = 'no section'
            s.emit({'ok': False, 'error': 'no_section', 'failed': failed,
                    'hint': 'Try the next candidate, or go to the image lane.'}, SS.EXIT_ERROR)
        known = {(f['t0'], f['t1']) for f in done}
        c['fine'] = [f for f in c.get('fine') or [] if (f['t0'], f['t1']) not in known] + done
        c['state'] = 'fine'
        st.note = f'{len(done)} sections'
        need = s.d['shot'].get('dur') or s.d['shot'].get('target_s')
        s.emit({'ok': True, 'cand': c['cand_id'], 'shot_needs_s': need, 'failed': failed or None,
                'sections': [{k: f[k] for k in ('window', 't0', 't1', 'every_s', 'cuts', 'takes', 'sheets')} for f in done],
                'next': (f'Read the sheets, then: shot.py judge --cand {c["cand_id"]} --stage final --in A --out B '
                         '--nf … --fi … --eq … --tf … --usable-as … --source-kind original|compilation|other '
                         '--ai-imagery yes|no --obs "what is seen"   (A and B inside one take)')})


if __name__ == '__main__':
    main()
