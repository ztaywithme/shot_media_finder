"""yt-dlp calls: metadata, section downloads, pacing, and what to do when YouTube blocks this machine's IP.

Order of defence: pace the calls and cache per video → on a bot check / HTTP 429 stop asking YouTube for a cooldown and
tell the caller (it moves on to other sources) → proxies from <state>/proxies.txt, when the user put some there →
cookies from <state>/cookies.txt, same condition. Proxy addresses never appear in any output.
"""
from __future__ import annotations

import json
import pathlib
import sys
import time

from . import common as C
from . import ff
from . import searx

BLOCK_MARKS = ('sign in to confirm you', 'not a bot', 'http error 429', 'too many requests')


def is_youtube(url):
    return searx.host_in(searx.host_of(url), ('youtube.com', 'youtu.be'))


def is_block(text):
    low = (text or '').lower()
    return any(m in low for m in BLOCK_MARKS)


def proxies():
    p = C.state_dir() / 'proxies.txt'
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding='utf-8', errors='replace').splitlines():
        line = line.strip()
        if line and not line.startswith('#'):
            out.append(line.replace('socks5://', 'socks5h://', 1))
    return out


def blocked_now():
    b = C.read_json(C.state_dir() / 'yt_block.json') or {}
    return float(b.get('until') or 0) > time.time()


def note_block(cfg):
    C.write_json(C.state_dir() / 'yt_block.json', {'until': time.time() + float(cfg['ytdlp']['block_cooldown_s']),
                                                   'noted': time.time()})


def pace(cfg, left):
    """Keep ytdlp.pace_s between two YouTube extractions (the wait is part of the step's time)."""
    path = C.state_dir() / 'yt_pace.json'
    last = float((C.read_json(path) or {}).get('last') or 0)
    wait = float(cfg['ytdlp']['pace_s']) - (time.time() - last)
    if wait > 0:
        time.sleep(min(wait, max(0.0, left - 3)))
    C.write_json(path, {'last': time.time()})


def version():
    """Installed yt-dlp version as (year, month, day), or None."""
    try:
        from importlib.metadata import version as dist_version
        return tuple(int(x) for x in dist_version('yt-dlp').split('.')[:3])
    except Exception:  # noqa: BLE001
        return None


def supports_js_runtimes():
    """--js-runtimes exists from yt-dlp 2025.11.12 on; an older yt-dlp rejects the flag outright."""
    v = version()
    return v is None or v >= (2025, 11, 12)


def cli(cfg, extra):
    y = cfg['ytdlp']
    base = [str(x) for x in (cfg.get('tools') or {}).get('ytdlp') or []] or [sys.executable, '-m', 'yt_dlp']
    cmd = base + ['--no-playlist', '--no-warnings', '--no-progress',
                  '--socket-timeout', str(y['socket_timeout_s']), '--retries', '2']
    if y.get('js_runtime') and supports_js_runtimes():
        cmd += ['--js-runtimes', str(y['js_runtime'])]
    cookies = C.state_dir() / 'cookies.txt'
    if cookies.exists():
        cmd += ['--cookies', str(cookies)]
    return cmd + list(extra)


def call(url, extra, timeout, cfg):
    """Run yt-dlp direct, then through proxies when YouTube blocks. → (run result, blocked: bool)"""
    yt = is_youtube(url)
    t_end = time.monotonic() + float(timeout)
    attempts = [None] + (proxies()[:int(cfg['ytdlp']['proxy_tries'])] if yt else [])
    if yt and blocked_now():
        attempts = attempts[1:]                      # direct would be refused again
        if not attempts:
            return {'rc': 1, 'out': '', 'err': 'YouTube is blocking this IP (cooldown) and no proxy is configured',
                    'timed_out': False, 'dur': 0.0}, True
    last, blocked = None, False
    for px in attempts:
        left = t_end - time.monotonic()
        if left < 4:
            break
        if yt:
            pace(cfg, left)
        r = C.run(cli(cfg, (['--proxy', px] if px else []) + list(extra) + [url]), max(3.0, t_end - time.monotonic()))
        r['err'] = C.scrub(r['err'])
        last = r
        if r['rc'] == 0 and not r['timed_out']:
            return r, False
        if yt and is_block(r['err']):
            blocked = True
            if px is None:
                note_block(cfg)
            continue
        break
    if last is None:
        last = {'rc': 1, 'out': '', 'err': 'no time left for yt-dlp', 'timed_out': True, 'dur': 0.0}
    return last, blocked


# ------------------------------------------------------------------ metadata
def info_path(key):
    return C.cache_dir('video', C.safe_name(key)) / 'info.json'


def info(url, key, timeout, cfg):
    """Metadata of one video, no download, cached per video. → (info | None, error | None, blocked)"""
    path = info_path(key)
    hit = C.read_json(path)
    if hit:
        return hit, None, False
    r, blocked = call(url, ['-J', '--skip-download'], timeout, cfg)
    if r['rc'] != 0 or r['timed_out']:
        return None, ('timeout' if r['timed_out'] else C.tail(r['err'], 240) or f"yt-dlp exit {r['rc']}"), blocked
    try:
        j = json.loads(r['out'])
    except ValueError:
        return None, 'yt-dlp printed no JSON', False
    C.write_json(path, j)
    return j, None, False


def max_height(j):
    hs = [int(f.get('height') or 0) for f in j.get('formats') or []
          if f.get('vcodec') not in (None, 'none') and not str(f.get('format_id', '')).startswith('sb')]
    hs = [h for h in hs if h]
    return max(hs) if hs else (int(j['height']) if j.get('height') else None)


def sub_track(j):
    """English subtitles: the uploader's first, then automatic ones. → (vtt url, kind) or (None, None)"""
    for kind in ('subtitles', 'automatic_captions'):
        tracks = j.get(kind) or {}
        for lang in list(tracks):
            if lang == 'en' or lang.startswith('en-'):
                for f in tracks[lang] or []:
                    if f.get('ext') == 'vtt' and f.get('url'):
                        return f['url'], kind
    return None, None


# ------------------------------------------------------------------ downloads
def _clear(stem):
    stem = pathlib.Path(stem)
    for p in stem.parent.glob(stem.name + '.*'):
        p.unlink(missing_ok=True)


def _produced(stem):
    stem = pathlib.Path(stem)
    return next((p for p in sorted(stem.parent.glob(stem.name + '.*'))
                 if p.suffix in ('.mp4', '.webm', '.mkv') and ff.ok_file(p)), None)


def _fmt(height):
    h = int(height)
    return f'bv*[height<={h}][ext=mp4]/bv*[height<={h}]/b[height<={h}]/wv*/w'


def section(url, a, b, height, out, timeout, cfg):
    """Download only [a, b] (source seconds), cut exactly at a (keyframes forced), video only, as mp4.
    → (path | None, error | None, blocked). The file's time 0 is source time a."""
    out = pathlib.Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if ff.ok_file(out):
        return str(out), None, False
    stem = out.with_name(out.stem + '.dl')
    _clear(stem)
    t_end = time.monotonic() + float(timeout)
    r, blocked = call(url, ['-f', _fmt(height), '--download-sections', f'*{float(a):.2f}-{float(b):.2f}',
                            '--force-keyframes-at-cuts', '--merge-output-format', 'mp4', '-o', str(stem) + '.%(ext)s'],
                      timeout, cfg)
    got = _produced(stem)
    if not got:
        _clear(stem)
        return None, ('timeout' if r['timed_out'] else C.tail(r['err'], 240) or 'no file produced'), blocked
    if got.suffix == '.mp4':
        got.replace(out)
    else:
        ff.to_mp4(got, out, max(5.0, t_end - time.monotonic()))
    _clear(stem)
    return (str(out), None, False) if ff.ok_file(out) else (None, 'conversion to mp4 failed', False)


def full(url, key, height, max_s, timeout, cfg):
    """Whole video up to `height`, cached per (video, height); only for videos up to max_s seconds.
    Uses yt-dlp's own downloader, which works through a proxy where a section download does not."""
    out = C.cache_dir('video', C.safe_name(key)) / f'full_h{int(height)}.mp4'
    if ff.ok_file(out):
        return str(out), None, False
    stem = out.with_name(out.stem + '.dl')
    _clear(stem)
    t_end = time.monotonic() + float(timeout)
    r, blocked = call(url, ['-f', _fmt(height), '--match-filter', f'duration <= {int(max_s)}',
                            '--merge-output-format', 'mp4', '-o', str(stem) + '.%(ext)s'], timeout, cfg)
    got = _produced(stem)
    if not got:
        _clear(stem)
        return None, ('timeout' if r['timed_out'] else C.tail(r['err'], 240) or 'no file produced'), blocked
    if got.suffix == '.mp4':
        got.replace(out)
    else:
        ff.to_mp4(got, out, max(5.0, t_end - time.monotonic()))
    _clear(stem)
    return (str(out), None, False) if ff.ok_file(out) else (None, 'conversion to mp4 failed', False)


def cached_full(key, min_height=0):
    """A whole-video copy already on disk, at least min_height high → path or None."""
    best = None
    for p in C.cache_dir('video', C.safe_name(key)).glob('full_h*.mp4'):
        try:
            h = int(p.stem.split('_h')[1])
        except (IndexError, ValueError):
            continue
        if h >= min_height and ff.ok_file(p) and (best is None or h > best[0]):
            best = (h, p)
    return str(best[1]) if best else None
