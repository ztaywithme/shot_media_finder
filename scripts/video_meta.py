#!/usr/bin/env python3
"""video_meta.py: read a video's metadata (no download) and apply the gates that need nothing else.

  video_meta.py --cand v01 v02        (no --cand: the next unread video of the search order)

Prints, per video: title, uploader, upload date, duration, description, chapters, best height, subtitles, and how
the coarse scan will work (storyboard / download / spans needed). A video that is live, shorter than the shot or
below the minimum height is rejected here.

A video this call had no time for stays unread (`skipped`), and so does one whose read ran out of time once: on a
Muse machine six videos were named in one call, YouTube reads are ytdlp.pace_s apart, the step's 40 s ended inside
the sixth, and that video was rejected for good as "metadata_failed: timeout" without a word from YouTube about it.
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from smflib import common as C          # noqa: E402
from smflib import given                # noqa: E402
from smflib import shotstate as SS      # noqa: E402
from smflib import storyboard as SB     # noqa: E402
from smflib import ytdlp as Y           # noqa: E402

AI_HINT = re.compile(r'ai[- ]generated|generated (?:with|by|using) ai|ai[- ]assisted|made with ai|ai imagery|ai images|'
                     r'midjourney|stable diffusion|dall[- ]?e', re.I)


def profile(j, cfg):
    v = cfg['video']
    dur = float(j.get('duration') or 0)
    sb = SB.pick(j.get('formats'), v['coarse_max_step_s'])
    sparse = None if sb else SB.pick(j.get('formats'), None)
    if sb:
        coarse = {'mode': 'storyboard', 'step_s': round(SB.step_of(sb), 1)}
    elif sparse:
        coarse = {'mode': 'storyboard_sparse', 'step_s': round(SB.step_of(sparse), 1),
                  'note': 'tiles are far apart; use --spans from chapters or subtitles'}
    elif dur and dur <= v['coarse_download_max_s']:
        coarse = {'mode': 'download'}
    else:
        coarse = {'mode': 'spans_needed', 'note': 'long video without storyboard: video_coarse.py needs --spans'}
    _url, sub_kind = Y.sub_track(j)
    up = str(j.get('upload_date') or '')
    text = f"{j.get('title') or ''}\n{j.get('description') or ''}"
    return {
        'title': j.get('title'), 'uploader': j.get('channel') or j.get('uploader'),
        'upload_date': f'{up[:4]}-{up[4:6]}-{up[6:8]}' if len(up) == 8 else None,
        'release_year': j.get('release_year'), 'duration_s': dur or None, 'max_height': Y.max_height(j),
        'description': (j.get('description') or '')[:700],
        'chapters': [{'t': round(float(c.get('start_time') or 0)), 'title': str(c.get('title') or '')[:80]}
                     for c in (j.get('chapters') or [])[:30]],
        'tags': (j.get('tags') or [])[:12], 'subtitles': {'subtitles': 'manual', 'automatic_captions': 'auto'}.get(sub_kind, 'none'),
        'coarse': coarse, 'ai_hint': bool(AI_HINT.search(text)),
        'live': bool(j.get('is_live')) or j.get('live_status') in ('is_live', 'is_upcoming'),
    }


def gate(p, shot, cfg, channels):
    v = cfg['video']
    need = float(shot.get('dur') or shot.get('target_s') or 0)
    if p['live']:
        return 'LIVE_STREAM'
    if p['duration_s'] and need and p['duration_s'] < need:
        return f"VIDEO_TOO_SHORT:{p['duration_s']:.0f}s<{need:.1f}s"
    if p['max_height'] and p['max_height'] < v['min_height']:
        return f"VIDEO_RESOLUTION_TOO_LOW:{p['max_height']}p<{v['min_height']}p"
    if str(p.get('uploader') or '').strip().lower() in channels:
        return 'BLOCKLIST_CHANNEL'
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--shot-id')
    ap.add_argument('--cand', nargs='*')
    args = ap.parse_args()

    s = SS.load(args.shot_id)
    cfg, shot = s.cfg, s.d['shot']
    with s.step('video_meta', SS.VIDEO) as st:
        L = s.d['lanes'][SS.VIDEO]
        ids = args.cand or [cid for cid in L.get('order') or [] if s.d['cands'][cid].get('state') == 'new'][:1]
        if not ids:
            s.emit({'ok': False, 'error': 'no_unread_video',
                    'hint': given.go_on(s) if s.d.get('given')
                    else 'search.py --lane video (next round) or go to the image lane.'}, SS.EXIT_ERROR)
        read = len([c for c in s.cands(SS.VIDEO) if c.get('state') != 'new'])
        channels = {str(x).strip().lower() for x in cfg['blocklist'].get('youtube_channels') or []}
        out = []
        for cid in ids:
            c = s.cand(cid)
            full = s.source_full(c.get('key'))
            if full:                                     # the video serves enough shots of the plan: not read at all
                why = f'source_used_in_{len(full)}_shots'
                c.update(state='rejected', reject_reason=why)
                out.append({'id': cid, 'rejected': why, 'used_in_shots': full})
                continue
            # one read: the wait between two YouTube calls, then the call itself
            need = 8 + (float(cfg['ytdlp'].get('pace_s') or 0) if Y.is_youtube(c['url']) else 0)
            if st.left() < need:
                out.append({'id': cid, 'skipped': 'no time left in this step; the video is still unread'})
                continue
            j, err, blocked = Y.info(c['url'], c['key'], st.left(2), cfg)
            if j is None:
                if blocked:
                    c.update(state='source_blocked', reject_reason='YOUTUBE_BLOCKED')
                    L['blocked'] = True
                elif err == 'timeout' and not c.get('meta_timeouts'):
                    # cut off by the clock, once: nothing was learned about the video. It stays unread; a second
                    # timeout rejects it, so a site that never answers is not asked for ever
                    c['meta_timeouts'] = 1
                    out.append({'id': cid, 'skipped': 'timed out; the video is still unread and may be read once more'})
                    continue
                else:
                    c.update(state='rejected', reject_reason=f'metadata_failed: {C.scrub(err or "")[:160]}')
                out.append({'id': cid, 'error': 'source_blocked' if blocked else 'metadata_failed', 'detail': C.scrub(err or '')[:200]})
                continue
            p = profile(j, cfg)
            c.update(title=p['title'] or c.get('title'), uploader=p['uploader'], upload_date=p['upload_date'],
                     duration_s=p['duration_s'], max_height=p['max_height'], ai_hint=p['ai_hint'])
            why = gate(p, shot, cfg, channels)
            c.update(state='rejected', reject_reason=why) if why else c.update(state='meta')
            # stretches of this video that are already the clip of another shot of the plan: a take may not overlap them
            p.update(id=cid, rejected=why, used_in_other_shots=s.used_takes(c['key']) or None)
            if c.get('given'):
                # what the request says about this video: its number there, its words, where to look first
                p['request'] = given.card(c)
            del p['live']
            out.append(p)
        blocked_now = any(o.get('error') == 'source_blocked' for o in out)
        unread = [o['id'] for o in out if o.get('skipped')]
        used_up = len([o for o in out if o.get('used_in_shots')])
        st.note = (f'{len(out) - len(unread) - used_up} read' + (f', {len(unread)} left unread' if unread else '')
                   + (f', {used_up} used up by other shots' if used_up else ''))
        ok_ids = [o['id'] for o in out if not o.get('error') and not o.get('rejected') and not o.get('skipped')]
        nxt = (f'video_subs.py --cand {ok_ids[0]} --terms "…" (when someone in the video would say the subject or the '
               f'action aloud: always for a shot that must show something being done), then video_coarse.py --cand '
               f'{ok_ids[0]}: a video of the right kind is rejected from its frames, not from what is written about '
               f'it') if ok_ids else (
            'YouTube cannot be used from this machine right now (see detail): read non-YouTube candidates, or go to '
            'the image lane' if blocked_now
            else 'video_meta.py (next video) or search.py --lane video')
        if s.d.get('given'):
            # a candidate of a request is looked at where the request says to look first; nothing is searched
            nxt = (given.first_look(s.cand(ok_ids[0]), cfg) if ok_ids
                   else 'YouTube cannot be used from this machine right now (see detail): read a candidate on another '
                        'site if the request names one, or shot.py finish' if blocked_now else given.go_on(s))
        if unread:
            nxt += f". Still unread: video_meta.py --cand {' '.join(unread)}"
        s.emit({'ok': True, 'videos': out, 'videos_read_so_far': read + len(ids) - len(unread), 'unread': unread or None,
                # when this many were read and nothing is ready, the next search round is due; it is not a limit
                'search_again_after': None if s.d.get('given') else s.read_max(),
                'youtube_blocked': blocked_now or None, 'next': nxt})


if __name__ == '__main__':
    main()
