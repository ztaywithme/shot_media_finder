#!/usr/bin/env python3
"""video_clip.py: fetch the accepted take as the final clip.

  video_clip.py --cand v01

Needs an accepted --stage final verdict. Downloads exactly [in, out] at the best height up to video.clip_max_height,
video only, as mp4. When that download fails it is tried again at video.clip_retry_heights, and after those the clip
is cut from the section already on disk (lower resolution). `fallback` says which of these happened and
`fallback_reason` why. The candidate becomes `ready` only when the file exists and passes the height gate.
"""
from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from smflib import common as C          # noqa: E402
from smflib import ff                   # noqa: E402
from smflib import given                # noqa: E402
from smflib import shotstate as SS      # noqa: E402
from smflib import ytdlp as Y           # noqa: E402


def download_clip(url, a, b, out, left, cfg):
    """[a, b] at clip_max_height, then at each lower retry height while time is left.
    left(margin) → seconds this step still has. → (path | None, blocked, [{'height', 'error'}] of what failed)"""
    v = cfg['video']
    top = int(v['clip_max_height'])
    heights = [top] + [int(h) for h in v.get('clip_retry_heights') or [] if int(v['fine_height']) < int(h) < top]
    failed = []
    for n, h in enumerate(heights):
        if n and left() < 40:
            break
        last = n == len(heights) - 1
        budget = left(12) if last else min(left(12), max(45.0, left() * 0.6))   # keep time for the next height
        path, err, blocked = Y.section(url, a, b, h, out, budget, cfg, prefer='res')
        if path:
            return path, False, failed
        failed.append({'height': h, 'error': C.scrub(err or 'download failed')[:160]})
        if blocked:
            return None, True, failed
    return None, False, failed


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--shot-id')
    ap.add_argument('--cand', required=True)
    args = ap.parse_args()

    s = SS.load(args.shot_id)
    cfg = s.cfg
    v = cfg['video']
    with s.step('video_clip', SS.VIDEO) as st:
        c = s.cand(args.cand)
        vd = c.get('verdict') or {}
        if c.get('state') == 'ready':
            s.emit(dict({'ok': True, 'cand': c['cand_id'], 'file': c.get('file'), 'already': True}, **s.progress(),
                        next='shot.py finish' if s.enough() else 'the next candidate, or shot.py finish'))
        if c.get('state') != 'accepted' or vd.get('in_s') is None:
            s.emit({'ok': False, 'error': 'not_accepted',
                    'hint': 'Only a candidate with an accepted --stage final verdict gets a clip.'}, SS.EXIT_ERROR)
        a, b = float(vd['in_s']), float(vd['out_s'])
        out = s.sub('video') / f"{c['cand_id']}_clip.mp4"
        out.unlink(missing_ok=True)
        L = s.d['lanes'][SS.VIDEO]
        path, blocked, failed = download_clip(c['url'], a, b, out, st.left, cfg)
        fallback = f"downloaded at a lower height after {failed[0]['height']}p failed" if path and failed else None
        why = '; '.join(f"{f['height']}p: {f['error']}" for f in failed) or None
        if not path:
            if blocked:
                L['blocked'] = True
            sec = next((f for f in c.get('fine') or [] if f['t0'] - 0.05 <= a and b <= f['t1'] + 0.05 and ff.ok_file(f.get('file'))), None)
            if sec and st.left() > 5:
                path = ff.cut(sec['file'], a - sec['t0'], b - sec['t0'], out, st.left(2))
                fallback = 'cut from the section downloaded for the fine frames'
        if not path:
            st.note = 'clip failed'
            s.emit({'ok': False, 'error': 'clip_failed', 'detail': why,
                    'hint': 'Run video_clip.py again if time allows, or use another candidate.'}, SS.EXIT_ERROR)
        pr = ff.probe(path, min(15, st.left(1)))
        h = pr.get('h')
        if h and h < int(v['min_height']):
            c.update(state='rejected', reject_reason=f"VIDEO_RESOLUTION_TOO_LOW:{h}p<{v['min_height']}p")
            st.note = 'clip too small'
            s.emit({'ok': False, 'error': 'clip_rejected', 'reason': c['reject_reason']}, SS.EXIT_ERROR)
        if h and h < int(v['soft_height']) and (c.get('max_height') or 0) >= int(v['soft_height']):
            # the verdict was scored on the source's best height; the file on disk is smaller
            pen = float(v['lowres_penalty']) * (v['soft_height'] - h) / max(1, v['soft_height'] - v['min_height'])
            vd['score'] = round(float(vd.get('score') or 0) - pen, 3)
            vd['soft_issues'] = list(dict.fromkeys((vd.get('soft_issues') or []) + ['LOW_RESOLUTION_CLIP']))
        c.update(file=path, width=pr.get('w'), height=h, clip_s=pr.get('dur'), clip_fallback=fallback,
                 clip_fallback_reason=why if fallback else None, state='ready')
        p = s.progress()
        st.note = 'clip ready'
        if p['stop_lane']:
            nxt = 'shot.py finish'
        elif s.d.get('given'):
            # accepted, and the shot goes on: the take is under the request's bar, or more media are wanted
            g, r = s.d['given'], vd.get('rules') or {}
            under = (f"This take is accepted with S {r.get('soft_total')} of {g.get('soft_max')}, under the request's "
                     f"stop ({given.stop_words(g)}). " if g.get('bar') is not None and not r.get('reaches_bar') else '')
            nxt = under + given.go_on(s)
        elif p['media_ready'] < p['media_wanted']:
            nxt = (f"{p['media_ready']} of {p['media_wanted']} media are ready: read the next candidate (video_meta.py); when "
                   'the video lane has no candidate or no time left, go to the image lane')
        else:
            nxt = 'shot.py finish, or read one more candidate if time is left'
        s.emit(dict({'ok': True, 'cand': c['cand_id'], 'file': path, 'width': pr.get('w'), 'height': h, 'clip_s': pr.get('dur'),
                     'in_s': a, 'out_s': b, 'fallback': fallback, 'fallback_reason': why if fallback else None,
                     'score': vd.get('score')}, **p, next=nxt))


if __name__ == '__main__':
    main()
