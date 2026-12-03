#!/usr/bin/env python3
"""video_coarse.py: lay the whole video (or chosen spans) out as labelled frame sheets.

  video_coarse.py --cand v01                       whole video
  video_coarse.py --cand v01 --spans 120-300,900-960   only these parts (source seconds; from chapters or subtitle hits)

Source of the frames, cheapest first: the YouTube storyboard (no video download) when its tiles are close enough;
otherwise real frames from a low-resolution copy (short videos) or from the given spans. Every cell is labelled with
its source time in seconds. Read the sheets, then name up to 3 windows with shot.py judge --stage coarse.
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
from smflib import storyboard as SB     # noqa: E402
from smflib import vtt                  # noqa: E402
from smflib import ytdlp as Y           # noqa: E402


def label(t):
    return f'{int(round(t))}s  {vtt.fmt_t(t)}'


def parse_spans(text, dur, cfg):
    out = []
    for item in str(text or '').split(','):
        a, sep, b = item.strip().partition('-')
        if not sep:
            continue
        try:
            a, b = float(a), float(b)
        except ValueError:
            continue
        b = min(b, a + float(cfg['video']['span_max_s']))
        if dur:
            b = min(b, float(dur))
        if b - a >= 2:
            out.append([a, b])
    return out[:int(cfg['video']['max_windows'])]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--shot-id')
    ap.add_argument('--cand', required=True)
    ap.add_argument('--spans')
    args = ap.parse_args()

    s = SS.load(args.shot_id)
    cfg = s.cfg
    v = cfg['video']
    with s.step('video_coarse', SS.VIDEO) as st:
        c = s.cand(args.cand)
        j = C.read_json(Y.info_path(c['key']))
        if not j:
            s.emit({'ok': False, 'error': 'no_metadata', 'hint': f'Run video_meta.py --cand {args.cand} first.'}, SS.EXIT_ERROR)
        if c.get('state') in ('rejected', 'source_blocked'):
            s.emit({'ok': False, 'error': 'candidate_rejected', 'reason': c.get('reject_reason')}, SS.EXIT_ERROR)
        dur = float(c.get('duration_s') or j.get('duration') or 0)
        spans = parse_spans(args.spans, dur, cfg)
        L = s.d['lanes'][SS.VIDEO]
        sdir, stem = s.sub('sheets'), s.sub('sheets') / f"{c['cand_id']}_coarse"
        for old in sdir.glob(f"{c['cand_id']}_coarse_*.jpg"):
            old.unlink(missing_ok=True)
        max_cells = int(v['coarse_max_cells'])
        cols, per = int(v['coarse_sheet_cols']), int(v['coarse_sheet_cols']) * int(v['coarse_sheet_rows'])
        paths, mode, step, note = [], None, None, None

        # 1) storyboard: no video download
        sb = SB.pick(j.get('formats'), v['coarse_max_step_s']) or SB.pick(j.get('formats'), None)
        if sb:
            tiles, step0 = SB.plan(sb, dur)
            sel, step = SB.select(tiles, step0, spans, max_cells)
            imgs = SB.fetch(sb, sel, lambda: st.left(8))
            if imgs:
                cells = [(im, label(t), False) for im, t in imgs]
                paths = sheets.sheets(cells, stem, cols, per)
                mode = 'storyboard'

        # 2) real frames from the given spans
        if not paths and spans:
            cells = []
            every = max(2.0, math.ceil(sum(b - a for a, b in spans) / max_cells))
            for a, b in spans:
                if st.left() < 15:
                    note = 'not every span was read: no time'
                    break
                sec, err, blocked = Y.section(c['url'], a, b, 240, s.sub('video') / f"{c['cand_id']}_span_{a:.0f}_{b:.0f}.mp4",
                                              st.left(8), cfg)
                if not sec:
                    if blocked:
                        L['blocked'] = True
                    note = f'span {a:.0f}-{b:.0f} failed: {C.scrub(err or "")[:120]}'
                    continue
                fr = ff.frames(sec, s.sub('video', 'frames'), f"{c['cand_id']}_s{a:.0f}", every, 320, min(40, st.left(3)))
                cells += [(p, label(a + n * every), False) for n, p in enumerate(fr)]
            if cells:
                paths, mode, step = sheets.sheets(cells, stem, cols, per), 'span_frames', every

        # 3) real frames from a low-resolution copy of a short video
        if not paths and not spans and dur and dur <= float(v['coarse_download_max_s']):
            full, err, blocked = Y.full(c['url'], c['key'], 240, v['coarse_download_max_s'], st.left(25), cfg)
            if full:
                every = max(3.0, math.ceil(dur / max_cells))
                fr = ff.frames(full, s.sub('video', 'frames'), f"{c['cand_id']}_c", every, 320, min(60, st.left(3)))
                cells = [(p, label(n * every), False) for n, p in enumerate(fr)]
                if cells:
                    paths, mode, step = sheets.sheets(cells, stem, cols, per), 'download_frames', every
            else:
                if blocked:
                    L['blocked'] = True
                note = f'download failed: {C.scrub(err or "")[:140]}'

        if not paths:
            if L.get('blocked') and Y.is_youtube(c['url']):
                c.update(state='source_blocked', reject_reason='YOUTUBE_BLOCKED')
                st.note = 'blocked'
                s.emit({'ok': False, 'error': 'source_blocked', 'detail': note,
                        'hint': 'YouTube cannot be used from this machine right now (see detail). Read a non-YouTube '
                                'candidate or go to the image lane.'}, SS.EXIT_ERROR)
            if not spans and not sb and dur > float(v['coarse_download_max_s']):
                st.note = 'spans needed'
                s.emit({'ok': False, 'error': 'spans_needed',
                        'hint': 'Long video without a storyboard. Pick up to 3 spans (each up to '
                                f"{v['span_max_s']} s) from the chapters or subtitle hits and pass --spans a-b,c-d.",
                        'chapters': [{'t': round(float(x.get('start_time') or 0)), 'title': str(x.get('title') or '')[:80]}
                                     for x in (j.get('chapters') or [])[:30]], 'sub_spans': c.get('sub_spans')}, SS.EXIT_ERROR)
            st.note = 'no frames'
            s.emit({'ok': False, 'error': 'no_frames', 'detail': note,
                    'hint': 'Try --spans, or reject this candidate (shot.py judge --stage coarse --reject NO_FRAMES).'}, SS.EXIT_ERROR)

        sparse = bool(step and step > float(v['coarse_max_step_s']) + 1e-6)
        c.update(state='coarse', coarse={'mode': mode, 'step_s': round(float(step), 1), 'sheets': paths, 'sparse': sparse,
                                         'spans': spans or None})
        st.note = f'{mode}, {len(paths)} sheets'
        s.emit({'ok': True, 'cand': c['cand_id'], 'title': c.get('title'), 'duration_s': dur or None, 'mode': mode,
                'step_s': round(float(step), 1), 'sheets': paths, 'cells_are_labelled': 'source seconds, then m:ss',
                'sparse': sparse or None, 'note': note,
                'sparse_hint': ('Cells are further apart than a short action lasts. If nothing fits but the video is '
                                'promising, run again with --spans around the likely parts.') if sparse else None,
                'next': (f'Read every sheet, then: shot.py judge --cand {c["cand_id"]} --stage coarse --windows a-b[,c-d] '
                         f"(up to {v['max_windows']} windows, each up to {v['window_max_s']} s). A stretch that shows "
                         'what the line is about and breaks nothing required is a window even when it misses part of '
                         'the shot idea: it is scored at the final stage. --reject CODE --obs "…" only when no stretch '
                         'shows what the line is about, or something required is broken')})


if __name__ == '__main__':
    main()
