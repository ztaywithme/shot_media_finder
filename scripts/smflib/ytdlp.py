"""yt-dlp calls: metadata, section downloads, pacing, and what to do when YouTube blocks this machine's IP.

Order of defence: pace the calls and cache per video → on a bot check / HTTP 429 stop asking YouTube for a cooldown and
tell the caller (it moves on to other sources) → proxies from <state>/proxies.txt, when the user put some there →
cookies from <state>/cookies.txt, same condition. Proxy addresses never appear in any output.

Certificates: yt-dlp checks servers against the machine's own CA store, as curl, git and this skill's other downloads
do. Left alone it prefers the list bundled with the `certifi` package and then ignores the machine's store, which fails
("self-signed certificate in certificate chain") on a network that re-signs TLS with its own CA. Verification is never
switched off.
"""
from __future__ import annotations

import json
import pathlib
import re
import sys
import time

from . import common as C
from . import ff
from . import searx

BLOCK_MARKS = ('sign in to confirm you', 'not a bot', 'http error 429', 'too many requests')
# yt-dlp's words for "the extractor itself broke": a player client that cannot cope with what YouTube sent this
# machine. It says nothing about the video, so another client is asked. Seen on a Muse machine with yt-dlp 2026.11.23:
# YouTube answered that IP's embed page without the page configuration, and web_embedded died on it with
# "An extractor error has occurred. (caused by KeyError('INNERTUBE_CONTEXT'))".
CLIENT_MARKS = ('an extractor error has occurred', 'please report this issue on')
CERT_MARKS = ('certificate_verify_failed', 'certificate verify failed')
CA_SOURCES = ('system', 'certifi')


def is_youtube(url):
    return searx.host_in(searx.host_of(url), ('youtube.com', 'youtu.be'))


def is_block(text):
    low = (text or '').lower()
    return any(m in low for m in BLOCK_MARKS)


def is_cert_error(text):
    low = (text or '').lower()
    return any(m in low for m in CERT_MARKS)


def is_client_error(text):
    low = (text or '').lower()
    return any(m in low for m in CLIENT_MARKS) and not is_cert_error(text)


def err_text(r, n=300):
    """What went wrong, read from the start of yt-dlp's last ERROR line (the end of that line is boilerplate)."""
    if r.get('timed_out'):
        return 'timeout'
    lines = [ln.strip() for ln in (r.get('err') or '').splitlines() if ln.strip()]
    errs = [ln for ln in lines if ln.startswith('ERROR')]
    text = errs[-1] if errs else (lines[-1] if lines else '')
    text = re.sub(r';?\s*please report this issue on .*$', '', text).strip()
    if is_cert_error(text):
        text = 'tls_untrusted: ' + text
    return text[:n] or f"yt-dlp exit {r.get('rc')}"


def ca_setting(cfg):
    want = str(cfg['ytdlp'].get('ca_certs') or 'auto').lower()
    return want if want in CA_SOURCES else 'auto'


def ca_source(cfg):
    """'system' or 'certifi'. With ytdlp.ca_certs = auto: what last worked on this machine, the system store first."""
    want = ca_setting(cfg)
    if want != 'auto':
        return want
    got = (C.read_json(C.state_dir() / 'yt_certs.json') or {}).get('source')
    return got if got in CA_SOURCES else 'system'


def note_ca(source):
    C.write_json(C.state_dir() / 'yt_certs.json', {'source': source, 'noted': time.time()})


def client_now():
    """The YouTube player client that last got past the bot check on this machine; None = yt-dlp's default set."""
    return (C.read_json(C.state_dir() / 'yt_client.json') or {}).get('client') or None


def note_client(client):
    C.write_json(C.state_dir() / 'yt_client.json', {'client': client, 'noted': time.time()})


def client_order(cfg):
    """Player clients to ask, in order. yt-dlp's default set comes first and ytdlp.fallback_clients follow; the one
    remembered for this machine moves to the front (it may be one doctor.py full found outside that list). A later
    client is asked only after the one before it was refused by the bot check or broke inside yt-dlp, never after an
    answer about the video itself."""
    names = [None] + [str(c) for c in cfg['ytdlp'].get('fallback_clients') or []]
    got = client_now()
    if got and re.fullmatch(r'[a-z][a-z0-9_]{1,30}', str(got)):
        if got in names:
            names.remove(got)
        names.insert(0, got)
    return names


def client_args(client):
    return ['--extractor-args', f'youtube:player_client={client}'] if client else []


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


def block_why():
    return (C.read_json(C.state_dir() / 'yt_block.json') or {}).get('why') or 'ip'


def note_block(cfg, why='ip'):
    """why: 'ip' (bot check / HTTP 429) or 'tls' (no CA list on this machine trusts what the network presents)."""
    C.write_json(C.state_dir() / 'yt_block.json', {'until': time.time() + float(cfg['ytdlp']['block_cooldown_s']),
                                                   'noted': time.time(), 'why': why})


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


def cli(cfg, extra, ca=None):
    y = cfg['ytdlp']
    base = [str(x) for x in (cfg.get('tools') or {}).get('ytdlp') or []] or [sys.executable, '-m', 'yt_dlp']
    cmd = base + ['--no-playlist', *([] if y.get('show_warnings') else ['--no-warnings']), '--no-progress',
                  '--socket-timeout', str(y['socket_timeout_s']), '--retries', '2']
    if y.get('js_runtime') and supports_js_runtimes():
        cmd += ['--js-runtimes', str(y['js_runtime'])]
    if (ca or ca_source(cfg)) == 'system':
        cmd += ['--compat-options', 'no-certifi']
    cookies = C.state_dir() / 'cookies.txt'
    if cookies.exists():
        cmd += ['--cookies', str(cookies)]
    return cmd + [str(x) for x in y.get('extra_args') or []] + list(extra)


def call(url, extra, timeout, cfg):
    """Run yt-dlp direct, then through proxies when YouTube blocks. → (run result, blocked: bool)
    On each route the bot check moves on to the next player client (client_order), and so does a client that broke
    inside yt-dlp (client_error). The route counts as refused when no client could read YouTube and the bot check
    answered at least one of them; clients that all broke are an error, not a block. blocked also covers a YouTube
    certificate that neither CA list trusts: the lane must stop asking YouTube.
    The result's 'attempts' lists every answer, e.g. ['direct web_embedded: client_error', 'direct: ok'], and
    'errors' what each failed one said. When a route is refused the result is the bot check's answer, not the last
    client's: that is what stopped the route. last_call() gives both lists for the most recent call."""
    yt = is_youtube(url)
    t_end = time.monotonic() + float(timeout)
    pxs = proxies()[:int(cfg['ytdlp']['proxy_tries'])] if yt else []
    attempts = [None] + pxs
    trail, errors = [], []

    def done(r, blocked):
        r['attempts'], r['errors'] = list(trail), list(errors)
        _LAST.clear()
        _LAST.update(attempts=r['attempts'], errors=r['errors'], blocked=bool(blocked))
        return r, blocked

    def failed(label, verdict, r):
        trail.append(f'{label}: {verdict}')
        errors.append({'attempt': label, 'answer': verdict, 'said': err_text(r, 240)})
    if yt and blocked_now():
        tls = block_why() == 'tls'
        attempts = [] if tls else attempts[1:]       # direct would be refused again; a proxy does not change the CA
        trail.append('direct: skipped (cooldown)')
        if not attempts:
            why = ('tls_untrusted: no CA list on this machine trusts the certificate presented for YouTube (cooldown)'
                   if tls else 'YouTube is blocking this IP (cooldown) and no proxy is configured')
            return done({'rc': 1, 'out': '', 'err': why, 'timed_out': False, 'dur': 0.0}, True)
    ca = ca_source(cfg)
    clients = client_order(cfg) if yt else [None]
    no_time = {'rc': 1, 'out': '', 'err': 'no time left for yt-dlp', 'timed_out': True, 'dur': 0.0}
    last, blocked = None, False

    def once(px, ca_now, client):
        args = (['--proxy', px] if px else []) + client_args(client) + list(extra) + [url]
        r = C.run(cli(cfg, args, ca_now), max(3.0, t_end - time.monotonic()))
        r['err'] = C.scrub(r['err'])
        return r

    for px in attempts:
        left = t_end - time.monotonic()
        if left < 4:
            break
        if yt:
            pace(cfg, left)
        via = 'direct' if px is None else f'proxy {pxs.index(px) + 1}'
        refused = False                              # no client on this route could read YouTube
        bot_checks, bot_answer = 0, None             # … how many of them the bot check answered, and its last answer
        for n, client in enumerate(clients):
            if n and t_end - time.monotonic() < 6:   # not every client was asked: that is no verdict on the route
                last, refused = dict(no_time), False
                trail.append(f'{via}: no time for another client')
                break
            label = via if client is None else f'{via} {client}'
            r = once(px, ca, client)
            if r['rc'] != 0 and is_cert_error(r['err']):
                other = CA_SOURCES[1 - CA_SOURCES.index(ca)]
                r2 = once(px, other, client) if ca_setting(cfg) == 'auto' and t_end - time.monotonic() > 6 else None
                if r2 is not None and not r2['timed_out'] and not is_cert_error(r2['err']):
                    ca, r = other, r2                # the other list is the one this network is trusted by
                    note_ca(other)
                else:
                    failed(label, 'tls_untrusted', r)
                    if yt:
                        note_block(cfg, 'tls')
                    return done(r, yt)
            last = r
            if r['rc'] == 0 and not r['timed_out']:
                if n:
                    note_client(client)              # asked first from now on
                trail.append(f'{label}: ok')
                return done(r, False)
            if yt and is_block(r['err']):
                failed(label, 'bot_check', r)
                refused, bot_checks, bot_answer = True, bot_checks + 1, r
                continue
            if yt and len(clients) > 1 and not r['timed_out'] and is_client_error(r['err']):
                failed(label, 'client_error', r)     # this client broke: it says nothing about the video
                refused = True
                continue
            failed(label, 'timeout' if r['timed_out'] else 'error', r)
            refused = False                          # an answer about this video, not about this machine
            break
        if not (refused and bot_checks):             # clients that all broke are yt-dlp's trouble, not a refused IP
            break
        blocked, last = True, bot_answer             # what the bot check said, not what a broken client said after it
        if px is None:
            note_block(cfg)
    return done(last if last is not None else dict(no_time), blocked)


_LAST = {}


def last_call():
    """'attempts', 'errors' and 'blocked' of the most recent call(): for a caller that only got (path, error, blocked)."""
    return dict(_LAST)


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
        return None, err_text(r), blocked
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


def select(height, prefer='h264'):
    """yt-dlp arguments choosing the picture, never above `height`. YouTube does not offer every height in H.264
    (a video can have 360p and 720p in H.264 and 480p only in AV1), so "best" needs a rule:
      'h264'  for frames to read: H.264, the cheapest to decode on a 1.5-CPU machine, unless it is much smaller
              than asked (below 70 % of `height`); then the best picture in any codec.
      'res'   for the final clip: the highest resolution first; H.264 only decides between equals."""
    h = int(height)
    rest = f'bv*[height<={h}]/b[height<={h}]/wv*/w'
    if prefer == 'res':
        return ['-f', rest, '-S', 'res,codec:h264']
    return ['-f', f'bv*[height<={h}][height>={int(h * 0.7)}][vcodec^=avc1]/{rest}']


def section(url, a, b, height, out, timeout, cfg, prefer='h264'):
    """Download only [a, b] (source seconds), cut exactly at a (keyframes forced), video only, as mp4.
    → (path | None, error | None, blocked). The file's time 0 is source time a. `prefer`: see select()."""
    out = pathlib.Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if ff.ok_file(out):
        return str(out), None, False
    stem = out.with_name(out.stem + '.dl')
    _clear(stem)
    t_end = time.monotonic() + float(timeout)
    # --force-keyframes-at-cuts makes ffmpeg re-encode the section; left alone it does so at its slow default
    # settings. video.section_encode sets the encoder (yt-dlp hands these to ffmpeg as output options).
    enc = str(cfg['video'].get('section_encode') or '').strip()
    r, blocked = call(url, [*select(height, prefer), '--download-sections', f'*{float(a):.2f}-{float(b):.2f}',
                            '--force-keyframes-at-cuts', *(['--downloader-args', f'ffmpeg_o:{enc}'] if enc else []),
                            '--merge-output-format', 'mp4', '-o', str(stem) + '.%(ext)s'],
                      timeout, cfg)
    got = _produced(stem)
    if not got:
        _clear(stem)
        return None, (err_text(r) if r['rc'] != 0 or r['timed_out'] else 'no file produced'), blocked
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
    r, blocked = call(url, [*select(height), '--match-filter', f'duration <= {int(max_s)}',
                            '--merge-output-format', 'mp4', '-o', str(stem) + '.%(ext)s'], timeout, cfg)
    got = _produced(stem)
    if not got:
        _clear(stem)
        return None, (err_text(r) if r['rc'] != 0 or r['timed_out'] else 'no file produced'), blocked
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
