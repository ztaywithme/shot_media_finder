"""Videos that are plain files on a server: a stock clip and its renditions. No yt-dlp, no player, no storyboard.

A source that hands out direct file links writes them into the video's cached metadata (`direct_files`), where
ytdlp.info() looks first. ytdlp.full() and ytdlp.section() then come here: the rendition is fetched once, whole (such
clips are seconds long), kept in the video's cache folder, and cut on this machine.
"""
from __future__ import annotations

import pathlib
import time
import urllib.error
import urllib.request

from . import common as C
from . import ff

CHUNK = 256 * 1024


def info_path(key):
    return C.cache_dir('video', C.safe_name(key)) / 'info.json'


def remember(key, info):
    """Write the metadata of a direct-file video where ytdlp.info() finds it (no call to any site is then needed)."""
    C.write_json(info_path(key), info)


def files(key):
    """The renditions of a direct-file video, smallest first → [{'url', 'height', 'width', 'fps', 'size'}]; [] for
    every other video."""
    j = C.read_json(info_path(key)) or {}
    out = [f for f in j.get('direct_files') or [] if str(f.get('url') or '').startswith('http') and f.get('height')]
    return sorted(out, key=lambda f: (int(f['height']), int(f.get('size') or 0)))


def max_bytes(cfg):
    return int(float(((cfg or {}).get('video') or {}).get('direct_max_mb') or 250) * 1e6)


def pick(renditions, height, limit=None):
    """The largest rendition not above `height`; when every one is above it, the smallest. A file over `limit` bytes
    is passed over while a smaller one exists."""
    rs = sorted(renditions, key=lambda f: (int(f['height']), int(f.get('size') or 0)))
    fit = [f for f in rs if not limit or int(f.get('size') or 0) <= limit] or rs[:1]
    under = [f for f in fit if int(f['height']) <= int(height)]
    return under[-1] if under else fit[0]


def download(url, out, timeout, limit):
    """One file → error text or None. Written aside, then renamed; never more than `limit` bytes; stops at `timeout`."""
    out = pathlib.Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + '.part')
    t_end = time.monotonic() + float(timeout)
    req = urllib.request.Request(url, headers={'User-Agent': C.UA, 'Accept': '*/*'})
    try:
        with urllib.request.urlopen(req, timeout=max(2.0, min(30.0, float(timeout)))) as r, open(tmp, 'wb') as f:
            got = 0
            while True:
                if time.monotonic() > t_end:
                    raise TimeoutError
                chunk = r.read(CHUNK)
                if not chunk:
                    break
                got += len(chunk)
                if got > limit:
                    raise ValueError(f'file larger than {limit // 1_000_000} MB')
                f.write(chunk)
    except urllib.error.HTTPError as e:
        tmp.unlink(missing_ok=True)
        return f'HTTP {e.code}'
    except TimeoutError:
        tmp.unlink(missing_ok=True)
        return 'timeout'
    except Exception as e:  # noqa: BLE001
        tmp.unlink(missing_ok=True)
        return f'{type(e).__name__}: {C.scrub(str(e))[:120]}'
    if not ff.ok_file(tmp):
        tmp.unlink(missing_ok=True)
        return 'the file is empty'
    tmp.replace(out)
    return None


def fetch(key, height, timeout, cfg=None):
    """A whole rendition of a direct-file video on disk → (path | None, error | None). It is named like the copies of
    ytdlp.full() (full_h<height>.mp4, by the rendition's real height), so ytdlp.cached_full() finds it too."""
    rs = files(key)
    if not rs:
        return None, 'not a direct-file video'
    limit = max_bytes(cfg)
    f = pick(rs, height, limit)
    out = C.cache_dir('video', C.safe_name(key)) / f"full_h{int(f['height'])}.mp4"
    if ff.ok_file(out):
        return str(out), None
    err = download(f['url'], out, timeout, limit)
    return (None, err) if err else (str(out), None)


def section(key, a, b, height, out, timeout, cfg=None):
    """[a, b] (source seconds) of a direct-file video as mp4 without sound, cut exactly on this machine.
    → (path | None, error | None). The file's time 0 is source time a."""
    t_end = time.monotonic() + float(timeout)
    full, err = fetch(key, height, max(5.0, float(timeout) - 10), cfg)
    if not full:
        return None, err
    got = ff.cut(full, a, b, out, max(5.0, t_end - time.monotonic()))
    return (got, None) if got else (None, 'the cut failed')
