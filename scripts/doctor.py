#!/usr/bin/env python3
"""doctor.py: is this machine ready, and how long do the steps really take here?

  doctor.py preflight   fast, run before every shot: tools, Python modules, SearXNG (started when it is down), disk
  doctor.py full        preflight + engine registry against config/engines.yml + one live query per engine group
                        + one real picture download + who signs TLS on this network + which YouTube pages the
                        machine can fetch (plain HTTP; the watch page also through yt-dlp's network code, with its
                        own headers and with plain ones; one call without a login) + a YouTube probe
                        (metadata, storyboard sheet, 5 s section; when YouTube refuses the IP, a few other clients)
                        + the SerpApi stand-in for the `youtube` engine when a key is there (what the account has
                        left, and one live search: one paid search). Writes <state>/measured.json.
  doctor.py video --url URL [--from 5 --to 10]
                        one video in depth: the formats this machine is given, yt-dlp's warnings, what the skill
                        picks at each height, and a real section download at each height with every client asked and
                        what it said. When a download fails, `routes` tries each way on its own: the section from
                        HTTPS formats, from HLS formats, and the smallest whole file. For "why is the clip small?"
                        and "why does no download work?". It ignores and clears the YouTube cooldown.

Exit code 0 when `problems` is empty, 1 otherwise. `preflight` lists what stops any shot; `full` adds what breaks a
lane (see `lanes`), and for YouTube says which layer fails: the certificate, the IP, or the download.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import pathlib
import shutil
import socket
import ssl
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from smflib import common as C          # noqa: E402

CA_ENV = ('SSL_CERT_FILE', 'SSL_CERT_DIR', 'REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE', 'NODE_EXTRA_CA_CERTS')
PROXY_ENV = ('HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY', 'http_proxy', 'ALL_PROXY', 'all_proxy')
# YouTube player clients worth a try when the default ones are refused, most promising first.
CLIENT_LADDER = ('android_vr', 'web_embedded', 'tv_simply', 'tv', 'web_safari', 'mweb', 'ios', 'android', 'web_music')
LADDER_TRIES = 5


def version(cmd):
    r = C.run(cmd, 15)
    return (r['out'] or r['err']).strip().splitlines()[0][:80] if r['rc'] == 0 and (r['out'] or r['err']).strip() else None


def searx_config(url, timeout=6):
    data, _u, _ct = C.http_get(url.rstrip('/') + '/config', timeout=timeout, max_bytes=8_000_000)
    return json.loads(data.decode('utf-8', 'replace'))


def preflight(cfg):
    checks, problems = {}, []
    for tool in ('ffmpeg', 'ffprobe'):
        checks[tool] = version([str(x) for x in cfg['tools'][tool]] + ['-version'])
        if not checks[tool]:
            problems.append(f'{tool} not found')
    jr = cfg['ytdlp'].get('js_runtime')
    if jr:
        checks[jr] = version([jr, '--version'])
        if not checks[jr]:
            problems.append(f'{jr} not found (yt-dlp needs a JavaScript runtime for YouTube)')
        elif jr == 'node':
            try:
                if int(checks[jr].lstrip('v').split('.')[0]) < 22:
                    problems.append(f'node {checks[jr]} is older than 22')
            except ValueError:
                pass
    checks['yt_dlp'] = version(([str(x) for x in cfg['tools'].get('ytdlp') or []] or [sys.executable, '-m', 'yt_dlp']) + ['--version'])
    if not checks['yt_dlp']:
        problems.append('yt-dlp is not installed in this Python')
    else:
        from smflib import ytdlp as Y
        if not Y.supports_js_runtimes():
            problems.append(f"yt-dlp {checks['yt_dlp']} is older than 2025.11.12 (no JavaScript runtime support for "
                            'YouTube): pip install -U "yt-dlp[default]"')
    for mod in ('PIL', 'numpy', 'yaml'):
        try:
            __import__(mod)
            checks[mod] = 'ok'
        except ImportError:
            checks[mod] = None
            problems.append(f'Python module {mod} missing')
    sx = cfg['searxng']
    try:
        checks['searxng'] = f"up, {len(searx_config(sx['url']).get('engines') or [])} engines"
    except Exception:  # noqa: BLE001
        r = C.searxng_start(cfg, 60) or {'err': 'starting SearXNG is switched off here', 'out': ''}
        try:
            checks['searxng'] = f"started now, {len(searx_config(sx['url']).get('engines') or [])} engines"
        except Exception as e:  # noqa: BLE001
            checks['searxng'] = None
            problems.append(f'SearXNG does not answer at {sx["url"]} ({type(e).__name__}); start log: {C.tail(r["err"] or r["out"], 160)}')
    free = shutil.disk_usage(C.state_dir()).free / 1e9
    checks['disk_free_gb'] = round(free, 1)
    if free < 2:
        problems.append(f'only {free:.1f} GB free under the state folder')
    block = C.read_json(C.state_dir() / 'yt_block.json') or {}
    left = float(block.get('until') or 0) - time.time()
    checks['youtube_cooldown_s'] = round(left) if left > 0 else 0
    if left > 0:
        checks['youtube_cooldown_why'] = block.get('why') or 'ip'
    from smflib import pexels, serpapi, wikimedia, ytcookies, ytproxy
    checks['youtube_backup'] = serpapi.state_word(cfg)       # the stand-in for the `youtube` engine; files only
    checks['google_images'] = serpapi.state_word(cfg, 'images')   # Google Images through SerpApi; the same keys
    checks['stock_pexels'] = pexels.state_word(cfg)          # stock footage for `stock_video` shots; files only
    checks['wikimedia'] = wikimedia.state_word(cfg)          # asked by name, or not at all; the config only
    checks['youtube_cookies'] = ytcookies.state_word(cfg)    # account cookies in <state>/youtube_cookies/; counts only
    checks['youtube_proxies'] = ytproxy.state_word(cfg)      # the lines of <state>/proxies.txt; counts only, no probe
    return checks, problems


def registry(cfg):
    sx = cfg['searxng']
    live = {e.get('name'): bool(e.get('enabled')) for e in searx_config(sx['url']).get('engines') or []}
    want = {}
    for key, state in (('images_on', True), ('videos_on', True), ('images_off', False), ('videos_off', False)):
        for name in sx.get(key) or []:
            want[name] = state
    missing = sorted(n for n in want if n not in live)
    wrong = sorted(n for n, st in want.items() if n in live and live[n] != st)
    return {'listed': len(want), 'on': sum(1 for n, st in want.items() if st and live.get(n) is True),
            'off': sum(1 for n, st in want.items() if not st and live.get(n) is False),
            'missing_from_registry': missing, 'wrong_state': wrong, 'pass': not missing and not wrong}


def engine_groups(cfg, lane):
    """→ [(group name, engines)] exactly as search.py asks them."""
    if lane == 'video':
        return [(f'round{n}', list(r.get('engines') or [])) for n, r in enumerate(cfg['video']['rounds'], 1)]
    return [(g, list((cfg['image']['groups'].get(g) or {}).get('engines') or [])) for g in cfg['image']['order_default']]


def summarize_group(resp, engines, lane):
    """One answer → (results per engine, asked engines without results, engines that answered without being asked)."""
    per = {}
    for r in resp.get('results') or []:
        if lane == 'video' or r.get('img_src'):
            per[r.get('engine')] = per.get(r.get('engine'), 0) + 1
    unresp = [u for u in resp.get('unresponsive_engines') or [] if isinstance(u, (list, tuple)) and u]
    stray = sorted((set(per) | {u[0] for u in unresp}) - set(engines))
    return per, [e for e in engines if e not in per], stray


def live_query(cfg, lane):
    """The test query, once per engine group. An engine that answers without being named means groups do not hold."""
    from smflib import searx
    sx = cfg['searxng']
    q = cfg['doctor']['test_video_query' if lane == 'video' else 'test_image_query']
    out = {'query': q, 'seconds': 0.0, 'results': 0, 'per_engine': {}, 'on_topic': {}, 'off_query_engines': [],
           'engines_without_results': [], 'unresponsive_engines': [], 'not_asked_but_answered': [], 'group_seconds': {},
           '_pictures': []}
    for name, engines in engine_groups(cfg, lane):
        if not engines:
            continue
        t0 = time.monotonic()
        resp = searx.query(sx['url'], q, 'videos' if lane == 'video' else 'images', engines, 40)
        dur = round(time.monotonic() - t0, 1)
        per, silent, stray = summarize_group(resp, engines, lane)
        # does each engine answer this question, or something else (its front page)? search.py drops the latter
        _kept, share, off = searx.split_off_query(resp.get('results') or [], q)
        out['on_topic'].update({e: f'{h}/{t}' for e, (h, t) in share.items()})
        out['off_query_engines'] = sorted(set(out['off_query_engines']) | set(off))
        if lane == 'image':                          # one address per engine, for the download check
            first = {}
            for r in resp.get('results') or []:
                if str(r.get('img_src') or '').startswith('http'):
                    first.setdefault(r.get('engine'), r['img_src'])
            out['_pictures'] += list(first.values())
        out['group_seconds'][name] = dur
        out['seconds'] = max(out['seconds'], dur)
        out['results'] += len(resp.get('results') or [])
        out['per_engine'].update(per)
        out['engines_without_results'] += silent
        out['unresponsive_engines'] += [u for u in resp.get('unresponsive_engines') or [] if u not in out['unresponsive_engines']]
        out['not_asked_but_answered'] = sorted(set(out['not_asked_but_answered']) | set(stray))
    return out


def picture_fetch(urls):
    """Download one real picture the way image_full.py does: through the machine's proxy and CA store."""
    last = None
    for url in urls[:4]:
        host = urllib.parse.urlsplit(url).hostname
        t0 = time.monotonic()
        try:
            data, _u, ctype = C.http_get(url, timeout=15, max_bytes=15_000_000)
            return {'ok': True, 'host': host, 'bytes': len(data), 'content_type': ctype.split(';')[0],
                    'seconds': round(time.monotonic() - t0, 1)}
        except Exception as e:  # noqa: BLE001
            last = {'ok': False, 'host': host, 'error': f'{type(e).__name__}: {e}'[:160]}
    return last or {'ok': False, 'error': 'the answers held no picture address'}


def document_search(cfg):
    """Document shots: scanned pages on archive.org found by their printed words. One search, one page lookup and
    the small picture of the page it names."""
    from smflib import iatext
    q = cfg['doctor'].get('test_text_query') or '"Home Audio Recording Act"'
    out = {'query': q}
    t0 = time.monotonic()
    t_end = t0 + 60
    try:
        rows, info = iatext.candidates(q, None, items=2, pages_per_item=1, left=lambda: t_end - time.monotonic())
        out.update(items_found=info['items_found'], pages=len(rows), search_seconds=round(time.monotonic() - t0, 1))
        if rows:
            t1 = time.monotonic()
            data, _u, ctype = C.http_get(rows[0]['thumbnail_src'], timeout=20, max_bytes=4_000_000)
            out.update(page=rows[0]['title'][:100], page_size=rows[0]['resolution'], thumbnail_bytes=len(data),
                       thumbnail_type=ctype.split(';')[0], thumbnail_seconds=round(time.monotonic() - t1, 1))
        out['ok'] = bool(rows) and out.get('thumbnail_bytes', 0) > 2000
    except Exception as e:  # noqa: BLE001
        out.update(ok=False, error=f'{type(e).__name__}: {e}'[:200])
    return out


# ------------------------------------------------------------------ TLS: who signs what this network presents?
def cert_name(rdns):
    """issuer / subject as ssl.getpeercert() gives it → 'O=…, CN=…'"""
    keep = {'organizationName': 'O', 'commonName': 'CN'}
    return ', '.join(f'{keep[k]}={v}' for rdn in rdns or () for k, v in rdn if k in keep) or None


def env_proxy(host):
    """The HTTP proxy this machine's environment sends HTTPS through → (host, port, auth header | None), or None."""
    if urllib.request.proxy_bypass(host):
        return None
    px = urllib.request.getproxies()
    raw = px.get('https') or px.get('all')
    if not raw:
        return None
    u = urllib.parse.urlsplit(raw if '://' in raw else 'http://' + raw)
    if u.scheme != 'http':
        raise RuntimeError(f'{u.scheme} proxy in the environment: not probed')
    auth = None
    if u.username:
        cred = f'{urllib.parse.unquote(u.username)}:{urllib.parse.unquote(u.password or "")}'
        auth = 'Basic ' + base64.b64encode(cred.encode()).decode()
    return u.hostname, u.port or 80, auth


def connect(host, timeout=6):
    """A stream to host:443 the way every tool on this machine gets one: through the environment's proxy (CONNECT)
    when there is one, else direct. → (socket, 'proxy' | 'direct')"""
    px = env_proxy(host)
    if px is None:
        return socket.create_connection((host, 443), timeout=timeout), 'direct'
    s = socket.create_connection(px[:2], timeout=timeout)
    try:
        s.sendall((f'CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n'
                   + (f'Proxy-Authorization: {px[2]}\r\n' if px[2] else '') + '\r\n').encode('ascii'))
        head = b''
        while b'\r\n\r\n' not in head and len(head) < 16384:       # byte by byte: the tunnel's own bytes stay unread
            chunk = s.recv(1)
            if not chunk:
                break
            head += chunk
        status = head.split(b'\r\n', 1)[0].decode('latin-1').split()
        if len(status) < 2 or status[1] != '200':
            raise OSError(f"the proxy answered CONNECT with: {' '.join(status)[:80] or 'nothing'}")
        return s, 'proxy'
    except Exception:
        s.close()
        raise


def _handshake(host, ctx, timeout=6):
    raw, via = connect(host, timeout)
    with raw:
        with ctx.wrap_socket(raw, server_hostname=host) as s:
            return s.getpeercert(), s.getpeercert(binary_form=True), via


def _issuer_unverified(host):
    """Who signed a certificate that no list trusts. Handshake only: nothing is sent, nothing received is trusted."""
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        _cert, der, _via = _handshake(host, ctx)
        pem = C.cache_dir('doctor') / 'peer.pem'
        pem.write_text(ssl.DER_cert_to_PEM_cert(der), encoding='ascii')
        return cert_name(ssl._ssl._test_decode_cert(str(pem)).get('issuer'))   # noqa: SLF001
    except Exception:  # noqa: BLE001
        return None


def tls_host(host, certifi_file):
    """Does each CA list trust what this network presents for `host`?"""
    out = {}
    try:
        out['via'] = 'proxy' if env_proxy(host) else 'direct'
    except Exception as e:  # noqa: BLE001
        out['via'] = str(e)[:60]
    lists = (('system', ssl.create_default_context),
             ('certifi', (lambda: ssl.create_default_context(cafile=certifi_file)) if certifi_file else None))
    for label, make in lists:
        if make is None:
            out[label] = 'certifi is not installed'
            continue
        try:
            cert, _der, _via = _handshake(host, make())
            out[label] = 'ok'
            out.setdefault('issuer', cert_name(cert.get('issuer')))
        except ssl.SSLCertVerificationError as e:
            out[label] = f'untrusted: {e.verify_message}'
        except Exception as e:  # noqa: BLE001
            out[label] = C.scrub(f'{type(e).__name__}: {e}')[:120]
    if 'issuer' not in out:
        out['issuer'] = _issuer_unverified(host) if any(str(out[k]).startswith('untrusted') for k in ('system', 'certifi')) else None
    return out


def tls_report(cfg):
    try:
        import certifi
        certifi_file = certifi.where()
    except ImportError:
        certifi_file = None
    paths = ssl.get_default_verify_paths()
    env = {k: os.environ[k] for k in CA_ENV if os.environ.get(k)}
    env.update({k: 'set' for k in PROXY_ENV if os.environ.get(k)})          # the value may hold a password
    return {'env': env, 'system_store': {'cafile': paths.cafile, 'capath': paths.capath},
            'hosts': {h: tls_host(h, certifi_file) for h in cfg['doctor'].get('tls_hosts') or []}}


# ------------------------------------------------------------------ YouTube
def other_clients(skip=()):
    """Player clients of the installed yt-dlp that need no sign-in and are neither among the ones it tries by default
    nor in `skip` (the configured fallback clients: yt-dlp calls already asked those)."""
    try:
        from yt_dlp.extractor.youtube._base import INNERTUBE_CLIENTS
        from yt_dlp.extractor.youtube._video import YoutubeIE
        usable = {n for n, c in INNERTUBE_CLIENTS.items() if not c.get('REQUIRE_AUTH')}
        default = set(getattr(YoutubeIE, '_DEFAULT_CLIENTS', ()))
        return [n for n in CLIENT_LADDER if n in usable and n not in default and n not in skip][:LADDER_TRIES]
    except Exception:  # noqa: BLE001      (yt-dlp internals moved: try the names as they are)
        return [n for n in CLIENT_LADDER if n not in skip][:LADDER_TRIES]


def client_ladder(cfg, url, min_height=0):
    """No configured client reads YouTube here (the bot check refused them, or they broke inside yt-dlp): is another
    one answered without sign-in? Stops at the first that is."""
    from smflib import storyboard as SB, ytdlp as Y
    out = []
    for name in other_clients({str(c) for c in cfg['ytdlp'].get('fallback_clients') or []}):
        Y.pace(cfg, 60)
        r = C.run(Y.cli(cfg, ['--extractor-args', f'youtube:player_client={name}', '-J', '--skip-download', url],
                        plain=True), 40)
        r['err'] = C.scrub(r['err'])
        if r['rc'] == 0 and not r['timed_out']:
            row = {'client': name, 'ok': True}
            try:
                j = json.loads(r['out'])
                row.update(max_height=Y.max_height(j), storyboard=bool(SB.pick(j.get('formats'), None)))
            except ValueError:
                pass
            # a client that only offers pictures smaller than the frames the skill reads is no way out: go on
            small = bool(min_height and row.get('max_height') and int(row['max_height']) < int(min_height))
            if small:
                row['too_small'] = True
            out.append(row)
            if small:
                continue
            break
        out.append({'client': name, 'ok': False, 'error': Y.err_text(r, 140)})
    return out


def clear_dir(folder):
    """Empty a work folder: the files and the folders an earlier run left in it."""
    for p in pathlib.Path(folder).glob('*'):
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p, ignore_errors=True)
        else:
            p.unlink(missing_ok=True)


def ytdlp_page_forms(cfg, url):
    """The watch page asked through yt-dlp's own network code, no login, one request per form: with yt-dlp's own
    headers, then with the two plain ones a call without a login carries (smflib/ytpages.py, with the yt_dlp module
    of the Python that runs this script; its --all asks one header at a time, for a closer look by hand)."""
    from smflib import ytdlp as Y
    script = pathlib.Path(__file__).resolve().parent / 'smflib' / 'ytpages.py'
    gap = min(1.0, float(cfg['ytdlp'].get('pace_s') or 0))
    r = C.run([sys.executable, script, '--url', url, '--ca', Y.ca_source(cfg), '--timeout', 10, '--ua', C.UA, '--gap', gap], 60)
    answer = [ln for ln in C.scrub(r['out'] or '').splitlines() if ln.startswith('{')]
    try:
        return json.loads(answer[-1])
    except (IndexError, ValueError):
        return {'ok': False, 'error': 'timeout' if r['timed_out'] else (C.scrub(C.tail(r['err'], 300)) or f"exit {r['rc']}")}


def page_forms_reading(t):
    """What the two forms of ytdlp_page_forms say, in one note; None when both were answered or none was asked."""
    forms = (t or {}).get('forms') or {}
    theirs, plain = (forms.get('as_ytdlp') or {}).get('ok'), (forms.get('plain_headers') or {}).get('ok')
    if not forms or (theirs and plain) or 'plain_headers' not in forms:
        return None
    start = "the watch page asked through yt-dlp's network code (youtube_pages.through_ytdlp): "
    if plain:
        return (start + "answered with the two plain headers, not with yt-dlp's own. Calls without a login carry the "
                'plain ones (ytdlp.headers)')
    if theirs:
        return (start + "answered with yt-dlp's own headers and not with the two plain ones a call without a login "
                'carries: the other way round from what ytdlp.headers was set for')
    return start + "answered neither with yt-dlp's own headers nor with the two plain ones"


def without_login(cfg, url, run=None):
    """One yt-dlp call without a login, as a shot's first call for a video the machine knows nothing about: the
    request headers of ytdlp.headers, no client and no player named. Is such a call answered from this address?
    → {'headers': how they were sent (ytdlp.headers_mode), 'answer': ok | bot_check | reload_page | no_player |
       client_error | tls_untrusted | timeout | error, 'page': what yt-dlp said when the watch page did not come
       (ytdlp.page_said), 's'} + formats, max_height when answered, said and warnings when not."""
    from smflib import ytdlp as Y
    r = (run or C.run)(Y.cli(cfg, ['-J', '--skip-download', url], plain=True), 60)
    err = C.scrub(r.get('err') or '')
    out = {'headers': Y.headers_mode(cfg), 'answer': 'error', 'page': Y.page_said(err) or None,
           's': round(float(r.get('dur') or 0), 1)}
    if r.get('timed_out'):
        out['answer'] = 'timeout'
    elif r.get('rc') == 0:
        try:
            j = json.loads(r.get('out') or '')
            out.update(answer='ok', formats=len(j.get('formats') or []), max_height=Y.max_height(j))
        except ValueError:
            out['said'] = 'yt-dlp ended well but printed no JSON'
    elif Y.is_cert_error(err):
        out['answer'] = 'tls_untrusted'
    elif Y.is_block(err):
        out['answer'] = 'reload_page' if Y.RELOAD_MARK in (Y.block_line(err) or '').lower() else 'bot_check'
    else:
        out['answer'] = Y.player_trouble(err) or ('client_error' if Y.is_client_error(err) else 'error')
    if out['answer'] not in ('ok', 'timeout') and 'said' not in out:
        out['said'] = Y.err_text({**r, 'err': err}, 240)
    if out['answer'] != 'ok':
        warned = []
        for ln in err.splitlines():
            ln = ln.strip()[:190]
            if ln.lower().startswith('warning') and 'retrying (' not in ln.lower() and ln not in warned:
                warned.append(ln)
        if warned:
            out['warnings'] = warned[-5:]
    return out


def without_login_reading(w, y=None):
    """The note for youtube_pages.without_login; None when the call was not made. y: what the YouTube probe that
    followed reports. On a Muse machine the bot check refused this call and, seconds later, the same call of the
    probe was answered: one refusal is not a verdict on the address."""
    if not (w or {}).get('answer'):
        return None
    how = {'plain': 'with the two plain headers of ytdlp.headers',
           'replaced': "with User-Agent and Accept replaced (yt-dlp is a program of its own here: the rest of its "
                       'headers cannot be left out)'}.get(w.get('headers'), "with yt-dlp's own headers")
    start = f'a YouTube call without a login, {how}, '
    if w['answer'] == 'ok':
        return (start + f"was answered on this machine: {w.get('formats')} formats up to {w.get('max_height')}p. Shots ask "
                'this way first; a step with a login follows only when it fails'
                + ('. What this machine remembered about a page that fails and a login to ask first was cleared, so '
                   'the YouTube probe below started as a shot does' if w.get('memory_cleared') else ''))
    if w.get('page'):
        return (start + f"did not get the watch page ({', '.join(w['page'])}) and ended with {w['answer']}: shots fall "
                'back on the step with a login')
    if w['answer'] == 'bot_check':
        text = start + 'got its watch page and was refused by the bot check'
        last = str(((y or {}).get('attempts') or [''])[-1])
        if not (y or {}).get('metadata') or not last.endswith(': ok'):
            return text
        if 'cookie' in last:
            return text + '; the YouTube probe that followed was answered with a login (youtube.attempts)'
        return (text + ', yet the same call was answered moments later in the YouTube probe (youtube.attempts): the bot '
                'check comes and goes on this address. A call that meets it goes on to the next client, then to a '
                'step with a login')
    return start + f"got its watch page and ended with {w['answer']}: {w.get('said')}"


PAGE_SAID = {'http_429': 'YouTube answered it with HTTP 429 (too many requests from this address)',
             'proxy_refused': "this machine's proxy refused the connection",
             'connection_closed': 'the connection was closed before the page came',
             'timeout': 'no answer came in time'}


def watch_page_reading(y, pages):
    """The note for a machine where yt-dlp did not get the watch page in the YouTube probe: what yt-dlp said about it
    (youtube.errors[].page, the calls on the machine's own address) set against the same page asked on its own a
    moment earlier (youtube_pages). A page that came then and not in the call is limited, not closed: seen on a Muse
    machine, where the request was answered with 200 and, seconds later inside yt-dlp's call, with HTTP 429."""
    said = []
    for row in (y or {}).get('errors') or []:
        if str(row.get('attempt') or '').startswith('direct'):
            said += [w for w in row.get('page') or [] if w not in said]
    if said:
        words = [PAGE_SAID.get(w) or (f'YouTube answered it with HTTP {w[5:]}' if w.startswith('http_') else 'it was not fetched')
                 for w in said]
        text = f"in the YouTube call yt-dlp did not get the watch page: {'; then '.join(words)} (youtube.errors[].warnings)"
    else:
        text = ('yt-dlp did not get the watch page from this machine a short while ago (remembered for '
                'ytdlp.page_rest_s; no call without a login was asked this time)')
    pages = pages or {}
    if (((pages.get('through_ytdlp') or {}).get('forms') or {}).get('as_ytdlp') or {}).get('ok'):
        text += ('. Asked on its own a moment earlier, the same request was answered (youtube_pages.through_ytdlp): the '
                 'page is not closed to yt-dlp, '
                 + ('YouTube limits how often this address may ask its pages' if 'http_429' in said
                    else 'it comes at some times and not at others'))
    elif (pages.get('watch_page') or {}).get('ok') is False:
        text += '. Plain HTTP did not get it either (youtube_pages.watch_page)'
    return text + ('. While that lasts a call without a login is not answered; a call with an account cookie leaves the '
                   'page out and is asked first. yt-dlp has no page to learn the player script from then: every call '
                   'names it up front (youtube.player)')


def youtube_pages(cfg):
    """Which YouTube pages this machine can fetch at all: plain HTTP, no login, one request each.
    watch_page: a call without a login needs it. iframe_api: names the player script YouTube uses now.
    player_script: every call that reads formats downloads it. What the last two say becomes this machine's pin for
    the player (smflib/ytplayer.py), so the YouTube probe that follows already uses it.
    without_login: when plain HTTP gets the watch page, one yt-dlp call without a login, asked the way a shot asks
    (the request headers of ytdlp.headers): is it answered from this address? It comes right after the page, before
    anything else asks YouTube. When it is answered, what the machine remembered from the time such calls failed
    (a page that cannot be fetched, a login to ask first, a refused address) is cleared: the YouTube probe that
    follows then starts as a shot does from now on.
    through_ytdlp: the same page asked through yt-dlp's network code with yt-dlp's own headers, then with the two
    plain ones (ytdlp_page_forms): does what ytdlp.headers was set for still hold here?"""
    from smflib import ytplayer
    s = ytplayer.settings(cfg)
    watch = str(cfg['doctor']['test_video_url']).replace('https://www.youtube.com', str(s['base_url']).rstrip('/'), 1)
    text, row = ytplayer._fetch(watch, float(s['timeout_s']), 8_000_000)
    if not row['ok']:                                # a connection this machine's proxy drops may come the next time
        text, again = ytplayer._fetch(watch, float(s['timeout_s']), 8_000_000)
        row = {**again, 'tries': 2}
    alone = None
    if row['ok']:
        row['watch_page'] = 'ytInitialPlayerResponse' in (text or '')      # the page itself, not a consent page
        time.sleep(min(1.0, float(cfg['ytdlp'].get('pace_s') or 0)))
        alone = without_login(cfg, watch)
        if alone.get('answer') == 'ok':
            from smflib import ytcookies, ytdlp as Y
            Y.note_page(cfg, False)
            ytcookies.forget()
            (C.state_dir() / 'yt_block.json').unlink(missing_ok=True)
            alone['memory_cleared'] = True
    got = ytplayer.refresh(cfg, force=True, script_always=True)
    tries = 1
    if not got.get('ok'):
        got, tries = ytplayer.refresh(cfg, force=True, script_always=True), 2
    out = {'watch_page': row, 'iframe_api': got.get('iframe_api'),
           'player_script': got.get('player_script') or {'ok': None, 'skipped': 'iframe_api named no player'},
           'player_tries': tries, 'player': ytplayer.summary(cfg)}
    if not row['ok']:
        why = {'skipped': 'plain HTTP does not get the watch page either'}
        return {**out, 'without_login': dict(why), 'through_ytdlp': why}
    return {**out, 'without_login': alone, 'through_ytdlp': ytdlp_page_forms(cfg, watch)}


def youtube_probe(cfg):
    from smflib import ff, storyboard as SB, ytcookies, ytdlp as Y, ytplayer, ytproxy
    url = cfg['doctor']['test_video_url']
    out, timing = {'url': url}, {}
    tmp = C.cache_dir('doctor')
    clear_dir(tmp)
    if Y.block_why() == 'tls':
        (C.state_dir() / 'yt_block.json').unlink(missing_ok=True)       # not a rate limit: test it again now
    t0 = time.monotonic()
    r, blocked = Y.call(url, ['-J', '--skip-download'], 60, cfg)
    timing['video_meta'] = round(time.monotonic() - t0, 1)
    out.update(ca_certs=Y.ca_source(cfg), client=Y.client_now() or 'default',
               fallback_clients=[str(c) for c in cfg['ytdlp'].get('fallback_clients') or []],
               cookies=ytcookies.summary(cfg), proxies=ytproxy.summary(cfg), player=ytplayer.summary(cfg),
               attempts=r.get('attempts') or [])
    failed = r['rc'] != 0 or r['timed_out']
    if failed:
        out.update(metadata=False, blocked=blocked, detail=Y.err_text(r, 500), errors=r.get('errors') or None)
        broke = any(str(a).endswith('client_error') for a in out['attempts'])
        if Y.page_fails_now():
            # a client without a login needs the watch page; while yt-dlp does not get that page here none of them is
            # answered, whatever its name: trying five more would only add refused requests
            out['other_clients_not_tried'] = 'yt-dlp does not get the watch page from this machine now'
        elif (blocked or broke) and not out['detail'].startswith('tls_untrusted'):
            # no configured client reads YouTube here (refused by the bot check, or broken inside yt-dlp): is another
            # one answered? The first that is gets remembered for this machine, and the probe goes on with it.
            out['other_clients'] = client_ladder(cfg, url, cfg['video']['fine_height'])
            works = next((c['client'] for c in out['other_clients'] if c.get('ok') and not c.get('too_small')), None)
            if works:
                Y.note_client(works)
                (C.state_dir() / 'yt_block.json').unlink(missing_ok=True)
                r, blocked = Y.call(url, ['-J', '--skip-download'], 60, cfg)
                out['attempts'] = out['attempts'] + (r.get('attempts') or [])
                failed = r['rc'] != 0 or r['timed_out']
                if not failed:
                    out.update(client=works, learned_client=works, blocked=False, detail=None)
        if failed:
            return out, timing
    j = json.loads(r['out'])
    if r.get('errors') and not out.get('errors'):
        out['errors'] = r['errors']                  # what the steps before the one that was answered said
    out.update(metadata=True, max_height=Y.max_height(j), subtitles=Y.sub_track(j)[1])
    sb = SB.pick(j.get('formats'), cfg['video']['coarse_max_step_s']) or SB.pick(j.get('formats'), None)
    if sb:
        tiles, _step = SB.plan(sb, float(j.get('duration') or 0))
        t0 = time.monotonic()
        got = SB.fetch(sb, tiles[:9], lambda: 20.0)
        timing['storyboard_sheet'] = round(time.monotonic() - t0, 1)
        out.update(storyboard=bool(got), storyboard_step_s=round(SB.step_of(sb), 1))
    else:
        out['storyboard'] = False
    t0 = time.monotonic()
    path, err, blocked = Y.section(url, 20, 25, cfg['video']['fine_height'], tmp / 'probe.mp4', 90, cfg)
    timing['section_5s'] = round(time.monotonic() - t0, 1)
    out.update(section=bool(path), section_blocked=blocked or None, section_detail=None if path else C.scrub(err or '')[:300])
    # every step asked for the download and what it said: metadata can work while a download is refused, and a
    # download that fails without a login is asked once with one
    did = Y.last_call()
    out.update(section_attempts=did.get('attempts'), section_errors=did.get('errors') or None)
    if path:
        out['section_probe'] = ff.probe(path)
        t0 = time.monotonic()
        out['ffmpeg_steps'] = ffmpeg_steps(cfg, path)
        timing['ffmpeg_steps'] = round(time.monotonic() - t0, 1)
    elif not blocked:
        # what video_fine.py falls back on: the whole video with yt-dlp's own downloader, cut on this machine
        key = 'doctor:probe'
        t0 = time.monotonic()
        full, err2, _blocked = Y.full(url, key, 240, cfg['video']['full_download_max_s'], 150, cfg)
        timing['whole_video_240p'] = round(time.monotonic() - t0, 1)
        out.update(whole_video=bool(full), whole_video_detail=None if full else C.scrub(err2 or '')[:300])
        if full:
            out['whole_video_probe'] = ff.probe(full)
        shutil.rmtree(C.cache_dir('video', C.safe_name(key)), ignore_errors=True)
    return out, timing


def ffmpeg_steps(cfg, path):
    """What video_fine.py and video_clip.py do with a downloaded section, on the probe file: one frame per second,
    a contact sheet, the scan for changes of take, an exact H.264 cut."""
    from smflib import ff, sheets
    tmp = C.cache_dir('doctor')
    out = {}
    enc = C.run(ff.tool('ffmpeg') + ['-hide_banner', '-encoders'], 15)
    out['libx264'] = 'libx264' in (enc['out'] or '')
    dec = C.run(ff.tool('ffmpeg') + ['-hide_banner', '-decoders'], 15)
    # YouTube offers some heights only in AV1; without a software AV1 decoder those cannot be read
    out['av1_decoders'] = sorted({w for ln in (dec['out'] or '').splitlines() for w in ln.split()[1:2] if 'av1' in w})
    frames = ff.frames(path, tmp / 'frames', 'probe', 1.0, 480, 40)
    out['frames'] = len(frames)
    try:
        made = sheets.sheets([(p, f'{n}s', False) for n, p in enumerate(frames)], tmp / 'probe_fine', 4, 12, (384, 216))
        out['sheet'] = bool(made) and all(pathlib.Path(p).stat().st_size > 1000 for p in made)
    except Exception as e:  # noqa: BLE001
        out.update(sheet=False, sheet_error=f'{type(e).__name__}: {e}'[:120])
    # threshold 0: every changed frame is reported, so an empty answer means the scan itself does not work here
    out['scene_scan'] = len(ff.scene_cuts(path, 0.0, 40)) > 0
    cut = ff.cut(path, 1.0, 3.0, tmp / 'probe_cut.mp4', 60)
    out['cut'] = ff.probe(cut) if cut else False
    out['ok'] = bool(out['frames'] and out['sheet'] and out['scene_scan'] and out['cut'])
    return out


ROUTE_SAID = ('error', 'http error', 'forbidden', 'too many requests', 'sign in', 'unable to', 'warning')


def download_routes(cfg, url, a, b, height):
    """Which way of downloading works for this video on this machine? Three direct yt-dlp runs with the client the
    machine uses now, no cooldown and no other client in between: the section [a, b] from formats served over plain
    HTTPS, the same from HLS formats (both cut by ffmpeg), and the smallest whole file with yt-dlp's own downloader.
    Each row: did a file come, how long it took, which format yt-dlp took, and what was said when it failed."""
    from smflib import ytdlp as Y
    tmp = C.cache_dir('doctor')
    h = int(height)
    cut = ['--download-sections', f'*{float(a):.2f}-{float(b):.2f}', '--force-keyframes-at-cuts']
    enc = str(cfg['video'].get('section_encode') or '').strip()
    if enc:
        cut += ['--downloader-args', f'ffmpeg_o:{enc}']
    def pick(proto):                                 # H.264 first, as the skill's own selector for frames to read
        return f'bv*[height<={h}][vcodec^=avc1][protocol^={proto}]/bv*[height<={h}][protocol^={proto}]'

    ways = [('section, https formats', ['-f', pick('http'), *cut]),
            ('section, hls formats', ['-f', pick('m3u8'), *cut]),
            ('whole file, smallest, yt-dlp downloader', ['-f', 'wv*[protocol^=http]/wv*'])]
    from smflib import ytcookies
    rows = []
    for n, (name, args) in enumerate(ways):
        stem = tmp / f'debug_route{n}'
        Y.pace(cfg, 60)
        # as the machine asks now: with an account cookie while cookies come first, else the client it remembers
        got_ck = ytcookies.pick(cfg) if ytcookies.preferred() else None
        lease = ytcookies.lease(got_ck[0]) if got_ck else None
        t0 = time.monotonic()
        try:
            r = C.run(Y.cli(cfg, [*([] if lease else Y.client_args(Y.client_now())), *args, '--merge-output-format', 'mp4',
                                  '--no-simulate', '--print', '%(format_id)s | %(protocol)s | %(vcodec)s | %(width)sx%(height)s',
                                  '-o', str(stem) + '.%(ext)s', url], cookies=lease, plain=True), 80)
        finally:
            ytcookies.release(lease)
        got = next((p for p in sorted(tmp.glob(stem.name + '.*')) if p.stat().st_size > 1000), None)
        row = {'way': name, 'ok': bool(got), 'seconds': round(time.monotonic() - t0, 1),
               'format': ((r['out'] or '').strip().splitlines() or [None])[-1], 'with_cookie': bool(lease) or None}
        if got:
            row['bytes'] = got.stat().st_size
        else:
            lines = [C.scrub(ln.strip())[:220] for ln in (r['err'] or '').splitlines() if ln.strip()]
            row['error'] = 'timeout' if r['timed_out'] else Y.err_text(r, 240)
            row['said'] = [ln for ln in lines if any(w in ln.lower() for w in ROUTE_SAID)][-6:] or lines[-3:]
            row['answer'] = 'bot_check' if Y.is_block(r['err']) else 'client_error' if Y.is_client_error(r['err']) else 'error'
        for p in tmp.glob(stem.name + '.*'):
            p.unlink(missing_ok=True)
        rows.append(row)
    return rows


def video_debug(cfg, url, a, b):
    """Why does one video download the way it does on this machine? The formats as this machine is given them,
    yt-dlp's warnings, what the skill's selector takes at each height, a real section download [a, b] at each (with
    every client asked and what it said), and which way of downloading works at all (`routes`)."""
    import copy
    from smflib import ff, ytdlp as Y
    cfg = copy.deepcopy(cfg)
    v = cfg['video']
    tmp = C.cache_dir('doctor')
    for p in tmp.glob('debug_*'):
        p.unlink(missing_ok=True)
    cooldown = C.state_dir() / 'yt_block.json'
    cooldown.unlink(missing_ok=True)                 # this is a look at what happens now, not at what happened before
    out = {'url': url, 'section_encode': v.get('section_encode')}
    r, blocked = Y.call(url, ['-J', '--skip-download'], 90, cfg)
    out.update(client=Y.client_now() or 'default', attempts=r.get('attempts') or [], errors=r.get('errors') or None,
               warnings=[ln.strip()[:260] for ln in (r['err'] or '').splitlines() if ln.strip().startswith('WARNING')][:12])
    if r['rc'] != 0 or r['timed_out']:
        out.update(ok=False, blocked=blocked, detail=Y.err_text(r, 500))
        if blocked:
            cooldown.unlink(missing_ok=True)
            out['problem'] = ('YouTube refuses this machine right now (`errors`: what each client was told), so no '
                              'format could be listed and no download tried. That is YouTube\'s answer to this IP, not '
                              'a fault of this video. Run this again later; when it stays, the machine needs '
                              'account cookies in <state>/youtube_cookies/ or a proxy for yt-dlp')
        return out
    j = json.loads(r['out'])
    info = tmp / 'debug_info.json'
    info.write_text(r['out'], encoding='utf-8')
    rows = []
    for f in j.get('formats') or []:
        if str(f.get('format_id', '')).startswith('sb'):
            continue
        rows.append(' | '.join(str(x) for x in (
            f.get('format_id'), f.get('ext'), f"{f.get('width') or '-'}x{f.get('height') or '-'}", f"{f.get('fps') or '-'}fps",
            str(f.get('vcodec') or '-')[:14], 'sound' if f.get('acodec') not in (None, 'none') else 'no sound',
            f.get('protocol'), f"{round(float(f.get('tbr') or 0))}k", f"pref={f.get('preference')}",
            str(f.get('format_note') or '')[:40])))
    out.update(duration_s=j.get('duration'), max_height=Y.max_height(j), formats={'count': len(rows), 'rows': rows[:70]})
    fine = int(v['fine_height'])
    heights = sorted({int(v['clip_max_height']), fine, *(int(h) for h in v.get('clip_retry_heights') or [])}, reverse=True)
    out['picks'] = {}
    for h in heights:                                # from the saved answer: no request to YouTube
        prefer = 'h264' if h == fine else 'res'      # as video_fine.py and video_clip.py ask
        p = C.run(Y.cli(cfg, ['--load-info-json', str(info), *Y.select(h, prefer), '--simulate', '--print',
                              '%(format_id)s | %(ext)s | %(width)sx%(height)s | %(vcodec)s | %(protocol)s | %(format_note)s']), 40)
        out['picks'][str(h)] = (p['out'].strip().splitlines() or [Y.err_text(p, 200)])[-1][:200]
    out['sections'] = []
    for h in heights:
        cooldown.unlink(missing_ok=True)             # each height is really asked, whatever the one before it met
        t0 = time.monotonic()
        path, err, sec_blocked = Y.section(url, a, b, h, tmp / f'debug_{h}.mp4', 110, cfg, prefer='h264' if h == fine else 'res')
        row = {'asked_height': h, 'ok': bool(path), 'seconds': round(time.monotonic() - t0, 1)}
        if path:
            row.update(ff.probe(path), bytes=pathlib.Path(path).stat().st_size)
        else:
            did = Y.last_call()
            row.update(error=C.scrub(err or '')[:300], blocked=sec_blocked or None, attempts=did.get('attempts'),
                       errors=did.get('errors') or None)
        out['sections'].append(row)
    out['ok'] = bool(out['sections'] and out['sections'][0]['ok'])
    if not all(s['ok'] for s in out['sections']):
        cooldown.unlink(missing_ok=True)
        out['routes'] = download_routes(cfg, url, a, b, fine)
        cooldown.unlink(missing_ok=True)
    return out


def broken_clients(attempts):
    """The player clients that broke inside yt-dlp, read from a call's `attempts`
    ('direct web_embedded: client_error', 'proxy 1: client_error'). 'default' = the call that named no client."""
    out = set()
    for a in attempts or []:
        label, _sep, verdict = str(a).rpartition(': ')
        if verdict != 'client_error':
            continue
        words = label.split()
        rest = words[2:] if words[:1] == ['proxy'] else words[1:]
        if rest[:1] != ['cookie']:                   # "direct cookie 2" names an account's cookie, not a client
            out.add(rest[0] if rest else 'default')
    return sorted(out)


def youtube_problem(y):
    """One sentence when the video lane cannot use YouTube from this machine, else None."""
    if not y.get('metadata'):
        detail = str(y.get('detail') or '')
        if detail.startswith('tls_untrusted'):
            return ('YouTube: no CA list on this machine trusts the certificate this network presents (see tls.hosts '
                    'for who signed it); yt-dlp cannot read YouTube')
        broke = [a for a in y.get('attempts') or [] if str(a).endswith('client_error')]
        no_player = [a for a in y.get('attempts') or [] if str(a).endswith(('no_player', 'reload_page'))]
        if y.get('blocked'):
            return ('YouTube refuses this IP (bot check / HTTP 429); yt-dlp cannot read YouTube from here right now'
                    + (f'. It said: {detail[:150]}' if detail else '')
                    + ('. A player client also broke inside yt-dlp instead of answering (youtube.attempts)' if broke else '')
                    + ('. A call also ended for want of YouTube\'s player script (no_player / reload_page in '
                       'youtube.attempts; youtube_pages says which pages this machine can fetch)' if no_player else ''))
        if no_player:
            return ('yt-dlp could not get YouTube\'s player script on this machine, or YouTube no longer accepts the one '
                    f'named to it (youtube.player, youtube_pages): {detail[:160]}')
        if broke:
            return ('every YouTube player client asked broke inside yt-dlp on what YouTube sends this machine (an '
                    f'extractor error, not a bot check): {detail[:160]}. Update yt-dlp (pip install -U "yt-dlp[default]") '
                    'and run doctor.py full again')
        return f'YouTube metadata failed: {detail[:200]}'
    if not y.get('section') and not y.get('whole_video'):
        return (f"YouTube metadata works but no download does. Section: {str(y.get('section_detail') or '')[:160]} | "
                f"whole video: {str(y.get('whole_video_detail') or 'not tried')[:160]}")
    steps = y.get('ffmpeg_steps')
    if steps and not steps.get('ok'):
        failed = [k for k in ('frames', 'sheet', 'scene_scan', 'cut') if not steps.get(k)]
        return (f"ffmpeg cannot do what the video steps need on this machine: {', '.join(failed)} failed"
                + ('' if steps.get('libx264') else ' (this ffmpeg has no libx264 encoder)'))
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['preflight', 'full', 'video'])
    ap.add_argument('--url', help='video: the video to examine')
    ap.add_argument('--from', dest='a', type=float, default=5.0, help='video: section start, seconds')
    ap.add_argument('--to', dest='b', type=float, default=10.0, help='video: section end, seconds')
    args = ap.parse_args()
    cfg = C.config()
    if args.mode == 'video':
        if not args.url or args.b <= args.a:
            C.emit({'ok': False, 'error': 'bad_arguments', 'hint': 'doctor.py video --url URL [--from 5 --to 10]'}, 1)
        report = video_debug(cfg, args.url, args.a, args.b)
        C.emit(report, 0 if report.get('ok') else 1)
    checks, problems = preflight(cfg)
    report = {'ok': not problems, 'checks': checks, 'problems': problems}
    backup = None
    if args.mode == 'full':
        # the stand-in for the `youtube` engine does not need SearXNG: it is probed even when SearXNG is down.
        # The same call asks every key's account and, for the image lane, Google Images (`images`).
        from smflib import serpapi
        backup = report['youtube_backup'] = serpapi.doctor(cfg, cfg['doctor']['test_video_query'],
                                                           cfg['doctor'].get('test_image_query'))
        checks['youtube_backup'] = serpapi.state_word(cfg)
        checks['google_images'] = serpapi.state_word(cfg, 'images')
        # Wikimedia: one thumbnail asked by name (its robot policy; smflib/wikimedia.py)
        from smflib import wikimedia
        wm = report['wikimedia'] = wikimedia.doctor(cfg)
        if not wm.get('named'):
            report.setdefault('notes', []).append(
                'no contact for Wikimedia (wikimedia.contact): its engines are left out and its pictures are not offered')
        elif wm.get('ok') is False:
            report.setdefault('notes', []).append(
                f"Wikimedia does not answer this machine's named request: {wm.get('error')}"
                + (f" (Retry-After {wm['retry_after']})" if wm.get('retry_after') else '')
                + '; its pictures will fail at the thumbnail step with that reason')
        # stock footage: one live search at Pexels and the first bytes of one clip file (another host)
        from smflib import pexels
        stock_px = report['stock_pexels'] = pexels.doctor(cfg)
        checks['stock_pexels'] = pexels.state_word(cfg)
        if stock_px.get('enabled') and not stock_px.get('keys'):
            report.setdefault('notes', []).append(
                'no Pexels key in <state>/pexels_key.txt: shots whose plan allows `stock_video` get no stock footage')
        elif stock_px.get('ok') is False:
            tries = int(stock_px.get('tries') or 1)
            report.setdefault('notes', []).append(
                f"Pexels' video search does not work here: {stock_px.get('error')}"
                + (f" ({stock_px['detail']})" if stock_px.get('detail') else '')
                + (f', in {tries} tries' if tries > 1 else ''))
        elif (stock_px.get('file') or {}).get('ok') is False:
            report.setdefault('notes', []).append(
                f"Pexels answers the search, but its clip files cannot be fetched from this machine: "
                f"{stock_px['file'].get('error')}")
        elif stock_px.get('first_try'):
            ft = stock_px['first_try']
            report.setdefault('notes', []).append(
                f"Pexels' video search answered on the second try only (the first: {ft.get('error')}"
                + (f" ({ft['detail']})" if ft.get('detail') else '') + f" after {ft.get('seconds')} s); a shot sends "
                'such a search a second time as well')
        from smflib import ytproxy
        if ytproxy.lines():
            # can this machine use the proxies of <state>/proxies.txt at all? Nothing is sent to YouTube for this
            report['youtube_proxies'] = ytproxy.probe(cfg)
            checks['youtube_proxies'] = ytproxy.state_word(cfg)
    if args.mode == 'full' and checks.get('searxng'):
        notes, lanes = list(report.get('notes') or []), {'image': True, 'video': True}
        if not backup.get('key'):
            if backup.get('enabled') or checks.get('google_images') != 'off':
                notes.append('no SerpApi key in <state>/serpapi_key.txt: when the `youtube` engine gives nothing, '
                             'nothing stands in for it, and Google Images is not asked in the image lane')
        elif backup.get('ok') is False:
            notes.append(f"SerpApi does not work here: {backup.get('error')}"
                         + (f" ({backup['detail']})" if backup.get('detail') else '')
                         + '; nothing stands in for the `youtube` engine and Google Images is not asked')
        google = backup.get('google') or {}
        if google.get('ok') is False:
            notes.append(f"the SerpApi stand-in for `google videos` does not work here: {google.get('error')}"
                         + (f" ({google['detail']})" if google.get('detail') else ''))
        pictures = backup.get('images') or {}
        if pictures.get('ok') is False:
            notes.append(f"Google Images through SerpApi does not work here: {pictures.get('error')}"
                         + (f" ({pictures['detail']})" if pictures.get('detail') else ''))
        # several keys: the ones that cannot be used now, by their place in the file (never the key)
        for a in backup.get('accounts') or []:
            if a.get('error') or a.get('set_aside'):
                notes.append(f"SerpApi key {a['key']} of {backup.get('keys')} is not used now: "
                             + (f"{a['error']}" + (f" ({a['detail']})" if a.get('detail') else '') if a.get('error')
                                else f"set aside ({a['set_aside']})"))
        px = report.get('youtube_proxies') or {}
        if px.get('how') == 'direct':
            notes.append(f"{px['direct']} of the {px['probed']} proxies probed answer from this machine: yt-dlp goes "
                         "through them when YouTube refuses the machine's own address")
        elif px.get('how') == 'only_through_machine_proxy':
            notes.append('this machine cannot open a connection to the proxies of <state>/proxies.txt; its own proxy '
                         'would carry a tunnel to them, but yt-dlp cannot use them that way. That needs a relay on this '
                         'machine, which the skill does not have')
        elif px.get('how') == 'unreachable':
            notes.append('the proxies of <state>/proxies.txt cannot be reached from this machine, neither directly '
                         'nor through its own proxy (youtube_proxies.rows says where each one stops): no use here')
        try:
            report['registry'] = registry(cfg)
            if not report['registry']['pass']:
                problems.append('engine on/off state differs from config/engines.yml: run install/apply_engines.py')
        except Exception as e:  # noqa: BLE001
            problems.append(f'registry check failed: {type(e).__name__}')
        measured = {}
        for lane in ('image', 'video'):
            try:
                q = report[f'{lane}_query'] = live_query(cfg, lane)
                pictures = q.pop('_pictures')
                if lane == 'image' and q['results']:
                    report['picture_download'] = picture_fetch(pictures)
                    if not report['picture_download']['ok']:
                        lanes['image'] = False
                        problems.append(f"no picture could be downloaded: {report['picture_download'].get('error')}")
                measured['search'] = max(measured.get('search', 0), q['seconds'])
                if not q['results']:
                    lanes[lane] = False
                    problems.append(f'{lane} query returned nothing')
                if q['not_asked_but_answered']:
                    problems.append(f"{lane} search: SearXNG also asked engines that were not named "
                                    f"({', '.join(q['not_asked_but_answered'][:6])}); engine groups do not hold")
                if q['engines_without_results']:
                    notes.append(f"{lane} engines without results here: {', '.join(q['engines_without_results'])}")
                if q['off_query_engines']:
                    notes.append(f"{lane} engines that answered something else than the query (their results are "
                                 f"dropped by search.py): {', '.join(q['off_query_engines'])}")
            except Exception as e:  # noqa: BLE001
                lanes[lane] = False
                problems.append(f'{lane} query failed: {type(e).__name__}: {e}'[:160])
        report['document_search'] = document_search(cfg)
        if not report['document_search']['ok']:
            notes.append('document shots: scanned pages of archive.org cannot be searched from this machine; such '
                         'shots have only the picture engines')
        try:
            report['tls'] = tls_report(cfg)
        except Exception as e:  # noqa: BLE001
            notes.append(f'TLS report failed: {type(e).__name__}: {e}'[:160])
        if checks.get('yt_dlp') and checks.get('ffmpeg'):
            try:
                pages = report['youtube_pages'] = youtube_pages(cfg)
                if (pages.get('player_script') or {}).get('ok') is False:
                    notes.append("YouTube's player script cannot be downloaded from this machine "
                                 '(youtube_pages.player_script). yt-dlp downloads it for every video it reads formats '
                                 'of: while that lasts no call can, with a login or without')
                elif not (pages.get('iframe_api') or {}).get('ok'):
                    notes.append('this machine cannot ask YouTube which player script is current '
                                 '(youtube_pages.iframe_api): the one named to yt-dlp is the pin shipped with the skill '
                                 '(youtube_pages.player). YouTube drops old players after a while; an update of the '
                                 'skill brings a newer pin')
                reading = page_forms_reading(pages.get('through_ytdlp'))
                if reading:
                    notes.append(reading)
            except Exception as e:  # noqa: BLE001
                notes.append(f'YouTube page check failed: {type(e).__name__}: {e}'[:160])
            try:
                report['youtube'], timing = youtube_probe(cfg)
                report['youtube_timing_s'] = timing
                if report['youtube'].get('metadata'):
                    measured['video_meta'] = timing['video_meta'] + float(cfg['ytdlp']['pace_s'])
                if report['youtube'].get('section'):
                    measured['video_clip'] = timing['section_5s'] * 2
                elif report['youtube'].get('whole_video'):
                    measured['video_clip'] = timing['whole_video_240p']
                    notes.append('section downloads fail on this machine; frames and clips come from whole-video '
                                 f"downloads instead (slower, and only for videos up to {cfg['video']['full_download_max_s']} s)")
                why = youtube_problem(report['youtube'])
                if why:
                    lanes['video'] = False
                    problems.append(why)
                works = next((c['client'] for c in report['youtube'].get('other_clients') or []
                              if c.get('ok') and not c.get('too_small')), None)
                small = [f"{c['client']} ({c.get('max_height')}p)" for c in report['youtube'].get('other_clients') or []
                         if c.get('too_small')]
                if small:
                    notes.append(f"YouTube answers {', '.join(small)} without sign-in, but with pictures smaller than "
                                 'the skill reads: not used')
                broken = broken_clients(report['youtube'].get('attempts'))
                if broken:
                    notes.append(f"the YouTube player client(s) {', '.join(broken)} break inside yt-dlp on what YouTube "
                                 'sends this machine (an extractor error, not a bot check); another client is asked instead')
                if works and report['youtube'].get('learned_client') == works:
                    notes.append(f'YouTube answers the player client "{works}" without sign-in: this machine uses it from '
                                 'now on (<state>/yt_client.json). Add it to ytdlp.fallback_clients in config.local.yml to '
                                 'keep it when the state folder is emptied')
                elif works:
                    notes.append(f'YouTube answers the player client "{works}" without sign-in: add it to '
                                 'ytdlp.fallback_clients and run doctor.py full again')
                elif report['youtube'].get('other_clients'):
                    notes.append('no other YouTube player client is answered without sign-in from this IP: the video '
                                 'lane needs account cookies in <state>/youtube_cookies/ or <state>/proxies.txt here')
                from smflib import ytdlp as _Y
                if report['youtube'].get('other_clients_not_tried') or _Y.page_fails_now():
                    notes.append(watch_page_reading(report['youtube'], report.get('youtube_pages')))
                if report['youtube'].get('metadata') and report['youtube']['client'] != 'default':
                    notes.append(f"YouTube refuses yt-dlp's default clients from this IP; the client "
                                 f"\"{report['youtube']['client']}\" is answered and is used here")
            except Exception as e:  # noqa: BLE001
                lanes['video'] = False
                problems.append(f'YouTube probe failed: {type(e).__name__}: {e}'[:160])
            # read after the probe: whether the probe's own call without a login was answered says how much the
            # one call before it is worth
            reading = without_login_reading((report.get('youtube_pages') or {}).get('without_login'), report.get('youtube'))
            if reading:
                notes.append(reading)
        else:
            lanes['video'] = False
        if measured:
            # a step this run could not measure keeps the value of an earlier run
            old = (C.read_json(C.state_dir() / 'measured.json') or {}).get('step_cost_s') or {}
            measured = {**{k: v for k, v in old.items() if isinstance(v, (int, float))}, **measured}
            C.write_json(C.state_dir() / 'measured.json', {'step_cost_s': measured, 'measured_at': time.time()})
            report['measured_step_cost_s'] = measured
        report.update(ok=not problems, lanes=lanes, notes=notes)
    C.emit(report, 0 if report['ok'] else 1)


if __name__ == '__main__':
    main()
