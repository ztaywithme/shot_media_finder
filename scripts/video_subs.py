#!/usr/bin/env python3
"""video_subs.py: read a video's subtitles and find where the shot's words are spoken.

  video_subs.py --cand v01 --terms "howard johnson,orange roof,28 flavors"   names, actions and other ways to say them
  video_subs.py --cand v01 --terms "pause,paused,release,released,let go"    an action, in the forms it is spoken in
  video_subs.py --cand v01 --dump                                            also print the transcript (m:ss text)

The uploader's subtitles are used first, automatic ones second. Each hit becomes a span of ±10 s to look at.
A term matches whole words only ("release" does not find "released"), so name the forms. For a shot that must show
something being done this is how the moment is found: a presenter names the step while doing it, and the sheets of
video_coarse.py are seconds apart.
Missing or unreachable subtitles are not an error: go straight to video_coarse.py.
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys
import urllib.error

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from smflib import common as C          # noqa: E402
from smflib import shotstate as SS      # noqa: E402
from smflib import vtt                  # noqa: E402
from smflib import ytdlp as Y           # noqa: E402

STOP = {'with', 'from', 'that', 'this', 'into', 'over', 'near', 'home', 'analog', 'style', 'shot', 'wide', 'close',
        'their', 'there', 'while', 'being', 'show', 'shows', 'showing'}


def default_terms(shot):
    """Words to look for when --terms is not given: those of what the shot must show, then those of its subject.
    A plan writes the must-show as one sentence under `identity`, with the forms it may take in `must_show_any`."""
    subj, idn = shot.get('subject') or {}, shot.get('identity') or {}
    parts = []
    for value in (shot.get('must_show'), idn.get('must_show'), idn.get('must_show_any'), subj.get('entity')):
        parts += [str(x) for x in (value if isinstance(value, (list, tuple)) else [value]) if x]
    words = [w for w in re.findall(r'[a-z0-9][a-z0-9-]+', ' '.join(parts).lower()) if len(w) >= 4 and w not in STOP]
    return list(dict.fromkeys(words))[:10]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--shot-id')
    ap.add_argument('--cand', required=True)
    ap.add_argument('--terms')
    ap.add_argument('--dump', action='store_true')
    ap.add_argument('--max-chars', type=int, default=4000)
    args = ap.parse_args()

    s = SS.load(args.shot_id)
    with s.step('video_subs', SS.VIDEO) as st:
        c = s.cand(args.cand)
        j = C.read_json(Y.info_path(c['key']))
        if not j:
            s.emit({'ok': False, 'error': 'no_metadata', 'hint': f'Run video_meta.py --cand {args.cand} first.'}, SS.EXIT_ERROR)
        nxt = f'video_coarse.py --cand {args.cand}'
        tracks = Y.sub_tracks(j)
        if not tracks:
            c['subs'] = 'none'
            s.emit({'ok': True, 'subtitles': 'none', 'next': nxt})
        cache = Y.info_path(c['key']).with_name('subs.vtt')
        text, kind, failed = None, tracks[0][1], []
        if cache.exists():
            text = cache.read_text(encoding='utf-8', errors='replace')
        else:
            for url, track_kind in tracks:              # the uploader's track, then the automatic one
                if failed and st.left() < 5:
                    break
                try:
                    raw, _u, _ct = C.http_get(url, timeout=min(15, st.left(2)), max_bytes=3_000_000)
                    text, kind = raw.decode('utf-8', 'replace'), track_kind
                    cache.write_text(text, encoding='utf-8')
                    break
                except urllib.error.HTTPError as e:
                    failed.append(f'HTTP {e.code}')
                except Exception as e:  # noqa: BLE001
                    failed.append(type(e).__name__)
            if text is None:
                c['subs'] = 'unavailable'
                st.note = 'subtitles unavailable: ' + ', '.join(failed)
                s.emit({'ok': True, 'subtitles': 'unavailable', 'detail': ', '.join(failed), 'tracks_tried': len(failed),
                        'next': nxt})
        cues = vtt.parse(text)
        terms = [t.strip() for t in (args.terms or '').split(',') if t.strip()] or default_terms(s.d['shot'])
        hits, spans = vtt.match(cues, terms, pad=10.0, dur=c.get('duration_s'))
        spans = [[round(a, 1), round(b, 1)] for a, b in spans][:8]
        c.update(subs={'subtitles': 'manual', 'automatic_captions': 'auto'}[kind], sub_spans=spans)
        lines = vtt.compact(cues, args.max_chars)
        out = {'ok': True, 'subtitles': c['subs'], 'cues': len(cues), 'terms': terms,
               'hits': [f'{vtt.fmt_t(t)} [{int(t)}s] {text[:140]}' for t, text, _f in hits[:20]],
               'spans': [{'a': a, 'b': b, 'label': f'{vtt.fmt_t(a)}-{vtt.fmt_t(b)}'} for a, b in spans],
               'next': (f'video_coarse.py --cand {args.cand}' + (' --spans ' + ','.join(f'{a:.0f}-{b:.0f}' for a, b in spans[:3])
                                                                 if spans and (c.get('duration_s') or 0) > 600 else ''))}
        if args.dump or len(cues) <= 60:
            out['transcript'] = lines
        st.note = f'{len(hits)} hits'
        s.emit(out)


if __name__ == '__main__':
    main()
