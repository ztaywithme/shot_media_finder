#!/usr/bin/env python3
"""Stand-in for ffmpeg / ffprobe in the offline tests: fake_ff.py ffmpeg|ffprobe <arguments>.

  ffprobe                 → a 1920x1080 stream, duration $SMF_FAKE_DUR (default 26)
  ffmpeg … -f null -      → one scene change at 15.5 s (the scene-cut scan)
  ffmpeg … name_%04d.jpg  → eight frames
  ffmpeg … out.mp4        → a dummy file
"""
import json
import os
import sys

kind, argv = sys.argv[1], sys.argv[2:]
if '-version' in argv:
    print(f'{kind} version 0-fake')
    sys.exit(0)
if '-encoders' in argv:
    print(' V....D libx264              libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10 (codec h264)')
    sys.exit(0)
if '-decoders' in argv:
    print(' V....D h264                 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10')
    print(' V....D libdav1d             dav1d AV1 decoder by VideoLAN (codec av1)')
    sys.exit(0)
if kind == 'ffprobe':
    print(json.dumps({'streams': [{'width': 1920, 'height': 1080}],
                      'format': {'duration': os.environ.get('SMF_FAKE_DUR', '26.0')}}))
    sys.exit(0)
out = argv[-1]
if out == '-':
    sys.stderr.write('[Parsed_showinfo_1 @ 0x55] n:   0 pts:  15500 pts_time:15.5 duration:1 fmt:yuv420p\n')
    sys.exit(0)
if '%04d' in out:
    from PIL import Image
    for n in range(1, 9):
        Image.new('RGB', (480, 270), (n * 25, 90, 160)).save(out.replace('%04d', f'{n:04d}'), 'JPEG')
    sys.exit(0)
with open(out, 'wb') as f:
    f.write(b'\0' * 20000)
