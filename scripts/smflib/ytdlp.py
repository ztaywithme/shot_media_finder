"""yt-dlp calls: metadata, section downloads, pacing, and what to do when YouTube blocks this machine's IP.

Order of defence: pace the calls and cache per video → when the bot check / HTTP 429 answers, the next player client
→ then an account cookie from <state>/youtube_cookies/ (ytcookies.py), when the user put some there → then stop
asking YouTube for a cooldown and tell the caller (it moves on to other sources); proxies from <state>/proxies.txt
are another route for the same steps. Proxy addresses and cookie values never appear in any output.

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
import urllib.parse

from . import common as C
from . import ff
from . import searx
from . import stock

# "The page needs to be reloaded": YouTube's answer to a player request that carries no signature timestamp, or an
# outdated one (reproduced with a player 16 months old, without a login, from an address it does not refuse). On a
# Muse machine web_safari, mweb and calls with a login got it for a public video: yt-dlp could not fetch the page
# that names the player script, so it sent no timestamp (ytplayer.py). Nothing about the video: the route counts
# as refused, the trail says reload_page, and a cookie used then does not rest (the account is not at fault).
RELOAD_MARK = 'the page needs to be reloaded'
BLOCK_MARKS = ('sign in to confirm you', 'not a bot', 'http error 429', 'too many requests', RELOAD_MARK)
RATE_MARKS = ('http error 429', 'too many requests')
# yt-dlp 2026.11.23 broke like this when it had no address for the player script: a regular expression run over None
PLAYER_MARKS = ("expected string or bytes-like object, got 'nonetype'", 'cannot identify player')
# yt-dlp's words for "the extractor itself broke": a player client that cannot cope with what it got. It says nothing
# about the video, so another client is asked. Seen on a Muse machine with yt-dlp 2026.11.23: YouTube answered the
# watch page with HTTP 429, the machine's proxy then closed the connection on the embed page, and web_embedded died
# on the page it did not get: "An extractor error has occurred. (caused by KeyError('INNERTUBE_CONTEXT'))".
# yt-dlp only warned about the 429, so its warnings are read too (block_line).
CLIENT_MARKS = ('an extractor error has occurred', 'please report this issue on')
CERT_MARKS = ('certificate_verify_failed', 'certificate verify failed')
CA_SOURCES = ('system', 'certifi')


def is_youtube(url):
    return searx.host_in(searx.host_of(url), ('youtube.com', 'youtu.be'))


def _said(text, warnings):
    """yt-dlp's output line by line; its warnings only when asked for."""
    lines = [ln.strip() for ln in (text or '').splitlines() if ln.strip()]
    return lines if warnings else [ln for ln in lines if not ln.lower().startswith('warning')]


def block_line(text):
    """The line that says YouTube refuses this machine, or None: a line that is no warning and carries a bot-check
    mark, else any line that names HTTP 429, a warning too. When the watch page is answered with 429 yt-dlp only
    warns and goes on; what fails after it is the rate limit's doing, whatever the error then says."""
    for ln in _said(text, False):
        if any(m in ln.lower() for m in BLOCK_MARKS):
            return ln
    for ln in _said(text, True):
        if any(m in ln.lower() for m in RATE_MARKS):
            return ln
    return None


def is_block(text):
    return block_line(text) is not None


def is_cert_error(text):
    low = (text or '').lower()
    return any(m in low for m in CERT_MARKS)


def is_client_error(text):
    low = '\n'.join(_said(text, False)).lower()      # a warning may ask to "report this issue" about something else
    return any(m in low for m in CLIENT_MARKS) and not is_cert_error(text)


def player_trouble(text):
    """The call ended for want of YouTube's player script (ytplayer.py) → 'reload_page' (YouTube refused a request
    without a valid signature timestamp) | 'no_player' (yt-dlp broke on the address it never got) | None.
    Read from yt-dlp's errors; its warnings are left out."""
    low = '\n'.join(_said(text, False)).lower()
    if RELOAD_MARK in low:
        return 'reload_page'
    return 'no_player' if any(m in low for m in PLAYER_MARKS) else None


def err_text(r, n=300):
    """What went wrong, read from the start of yt-dlp's last ERROR line (the end of that line is boilerplate).
    For an answer call() counted as a refusal it is the line that says so (r['said']), which may be a warning."""
    if r.get('timed_out'):
        return 'timeout'
    if r.get('said'):
        return re.sub(r';?\s*please report this issue on .*$', '', str(r['said'])).strip()[:n]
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


def youtube_args(client=None, skip_page=False, player=None):
    """One --extractor-args for YouTube (yt-dlp keeps only the last one it is given): the player client(s), whether
    the watch page is left unfetched, and the player script named up front (STS@ID, see ytplayer.py)."""
    parts = (([f'player_client={client}'] if client else []) + (['player_skip=webpage'] if skip_page else [])
             + ([f'player_js_version={player}'] if player else []))
    return ['--extractor-args', 'youtube:' + ';'.join(parts)] if parts else []


PAGE_MARK = 'unable to download webpage'
_CLOSED = ('remotedisconnected', 'remote end closed', 'connection reset', 'connection aborted', 'connection broken',
           'incompleteread', 'eof occurred')


def page_said(text):
    """What yt-dlp said when it did not get the watch page, read from its output: 'http_429' (YouTube limits how often
    the address may ask its pages), 'http_<code>', 'proxy_refused', 'connection_closed', 'timeout', 'other'; each once,
    in the order said. [] when it said nothing about the page. Seen on a Muse machine in one call: http_429 for the
    first request, connection_closed for the retry, while the same request asked on its own seconds earlier got 200."""
    out = []
    for ln in str(text or '').lower().splitlines():
        if PAGE_MARK not in ln:
            continue
        code = re.search(r'http error (\d{3})', ln)
        if code:
            what = f'http_{code.group(1)}'
        elif 'too many requests' in ln:
            what = 'http_429'
        elif 'tunnel connection failed' in ln:
            what = 'proxy_refused'
        elif any(w in ln for w in _CLOSED):
            what = 'connection_closed'
        elif 'timed out' in ln or 'timeout' in ln:
            what = 'timeout'
        else:
            what = 'other'
        if what not in out:
            out.append(what)
    return out


def page_fails_now():
    """The watch page could not be fetched a short while ago (the machine's proxy dropped it, or YouTube answered it
    with HTTP 429). Seen on a Muse machine. A call with a login does not need that page; one without a login does:
    without it YouTube answers "Sign in to confirm you're not a bot" even to an address it has nothing against."""
    return float((C.read_json(C.state_dir() / 'yt_page.json') or {}).get('fails_until') or 0) > time.time()


def note_page(cfg, fails):
    path = C.state_dir() / 'yt_page.json'
    if fails:
        C.write_json(path, {'fails_until': time.time() + float(cfg['ytdlp'].get('page_rest_s') or 1800), 'noted': time.time()})
    else:
        path.unlink(missing_ok=True)


def proxies():
    """The lines of <state>/proxies.txt as yt-dlp takes them (see ytproxy.py for how they are used)."""
    from . import ytproxy
    return ytproxy.lines()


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


LAUNCHER = pathlib.Path(__file__).resolve().parent / 'ytdlp_run.py'


def plain_headers(cfg):
    """What a YouTube call without a login sends in place of yt-dlp's default request headers (ytdlp.headers: plain):
    the two headers of the skill's own fetches, its User-Agent and Accept: */*, and nothing else. → the changes for
    ytdlp_run.py, or None when ytdlp.headers says yt-dlp's own are to stay.
    yt-dlp's defaults are a Chrome User-Agent whose version it draws anew in every run, Accept for HTML,
    Accept-Language and Sec-Fetch-Mode: navigate. On a Muse machine the watch page came with the two plain headers
    every time it was asked (13 requests in 6 runs of doctor.py full), and a call without a login that carried them
    was answered (60 formats up to 2160p). With yt-dlp's own it was cut off or answered with HTTP 429 nearly every
    time, and replacing the User-Agent alone was not enough: the page came once of twice, and the call got 429."""
    if str(cfg['ytdlp'].get('headers') or 'plain').strip().lower() != 'plain':
        return None
    return {'drop': ['Sec-Fetch-Mode', 'Accept-Language'], 'set': {'User-Agent': C.UA, 'Accept': '*/*'}}


def _base(cfg):
    return [str(x) for x in (cfg.get('tools') or {}).get('ytdlp') or []] or [sys.executable, '-m', 'yt_dlp']


def headers_mode(cfg):
    """How a call without a login is sent here: 'plain' (through ytdlp_run.py), 'replaced' (yt-dlp is a program of its
    own here, tools.ytdlp: its command line replaces User-Agent and Accept and cannot leave the other two out) or
    'ytdlp' (its own defaults)."""
    if not plain_headers(cfg):
        return 'ytdlp'
    return 'plain' if _base(cfg)[-2:] == ['-m', 'yt_dlp'] else 'replaced'


def cli(cfg, extra, ca=None, cookies=None, plain=False, agent=None):
    """The yt-dlp command. plain: a YouTube call without a login, sent with plain_headers(); a call that carries
    cookies never is, it is left as it was answered so far. agent: a call to Wikimedia's servers, which is sent under
    that name and without the headers yt-dlp copies from a browser (smflib/wikimedia.py)."""
    y = cfg['ytdlp']
    base, replaced = _base(cfg), []
    spec = plain_headers(cfg) if plain and not cookies else None
    if agent:
        spec = {'drop': ['Sec-Fetch-Mode', 'Accept-Language'], 'set': {'User-Agent': str(agent), 'Accept': '*/*'}}
    if spec and base[-2:] == ['-m', 'yt_dlp']:
        base = base[:-2] + [str(LAUNCHER), '--smf-headers', json.dumps(spec, sort_keys=True)]
    elif spec:
        replaced = [x for name, value in spec['set'].items() for x in ('--add-headers', f'{name}:{value}')]
    # warnings stay on: yt-dlp only warns when YouTube answers a page with HTTP 429, and that is the real answer
    cmd = base + ['--no-playlist', '--no-progress', '--socket-timeout', str(y['socket_timeout_s']), '--retries', '2',
                  # a page the machine's proxy drops is dropped again: one more try, not three, on a shot's clock
                  '--extractor-retries', str(int(y.get('extractor_retries', 1)))]
    if y.get('js_runtime') and supports_js_runtimes():
        cmd += ['--js-runtimes', str(y['js_runtime'])]
    if (ca or ca_source(cfg)) == 'system':
        cmd += ['--compat-options', 'no-certifi']
    if cookies:                                      # a private copy of one account's cookies (ytcookies.lease)
        cmd += ['--cookies', str(cookies)]
    return cmd + replaced + [str(x) for x in y.get('extra_args') or []] + list(extra)


def call(url, extra, timeout, cfg):
    """_call(), and for a video on Wikimedia's servers the way its robot policy asks (smflib/wikimedia.py): under the
    skill's name, as one of the two requests the machine may have at work, and not at all while Wikimedia asked for a
    pause or no contact is set. → (run result, blocked: bool)"""
    from . import wikimedia as WM
    if not WM.ours(url, cfg):
        return _call(url, extra, timeout, cfg)
    t0 = time.monotonic()
    try:
        with WM.visit(url, cfg, patience=max(0.0, float(timeout) - 20), wait=min(20.0, float(timeout) / 3)) as ua:
            r, blocked = _call(url, extra, max(3.0, float(timeout) - (time.monotonic() - t0)), cfg, agent=ua)
            if r['rc'] != 0 and re.search(r'HTTP Error 429|Too Many Requests', r.get('err') or '', re.I):
                WM.note_refusal(None, cfg)           # yt-dlp does not pass Retry-After on: the config's pause
            return r, blocked
    except WM.Refused as e:
        r = {'rc': 1, 'out': '', 'err': str(e), 'timed_out': False, 'dur': 0.0, 'attempts': ['direct: not asked'],
             'errors': [{'attempt': 'direct', 'answer': 'not asked', 'said': str(e)}]}
        _LAST.clear()
        _LAST.update(attempts=r['attempts'], errors=r['errors'], blocked=False)
        return r, False


def _call(url, extra, timeout, cfg, agent=None):
    """Run yt-dlp direct, then through proxies when YouTube blocks. → (run result, blocked: bool)
    On each route the bot check moves on to the next player client (client_order), and so does a client that broke
    inside yt-dlp (client_error). When no client was answered, an account cookie is asked (ytcookies): the step with
    a login comes last, unless a cookie was answered a short while ago, then it comes first. A call without a login
    carries plain request headers instead of yt-dlp's own (plain_headers()). A download that fails without a login, for a reason
    that is neither the bot check nor a broken client, is asked once with a login before the failure counts as an
    answer about the video: the address may be what was refused. The route counts as
    refused when nothing could read YouTube and the bot check answered at least once; clients that all broke are an
    error, not a block. blocked also covers a YouTube certificate that neither CA list trusts: the lane must stop
    asking YouTube.
    After the machine's own address was refused (or while it is in its cooldown) the same steps are taken through
    the proxies of <state>/proxies.txt, one after the other (ytproxy: each is probed before use; one that fails or is
    refused rests). Steps with a login stay on the machine's own address unless ytdlp.cookies.through_proxy is set.
    While the watch page cannot be fetched from the machine, yt-dlp has no page to learn YouTube's player script
    from: every call on the machine's own address then names the script up front (ytplayer.py). Where calls without
    a login carry plain headers, a call with a login does both from its first try, whatever the page does: it keeps
    yt-dlp's own headers, and with those the page seldom comes on such a machine. A call with a login
    that still ended for want of the script (no_player, reload_page) is asked once more with the same cookie and
    the player named, after asking YouTube which one is current when the one named was not accepted.
    The result's 'attempts' lists every answer, e.g. ['direct: bot_check', 'proxy 2: ok'], and 'errors' what each
    failed one said. When a route is refused the result is the bot check's answer, not the last step's: that is
    what stopped the route. last_call() gives both lists for the most recent call."""
    from . import ytcookies as YC
    from . import ytplayer as YPL
    from . import ytproxy as YP
    yt = is_youtube(url)
    t_end = time.monotonic() + float(timeout)
    trail, errors = [], []

    def done(r, blocked):
        r['attempts'], r['errors'] = list(trail), list(errors)
        _LAST.clear()
        _LAST.update(attempts=r['attempts'], errors=r['errors'], blocked=bool(blocked))
        if yt:                                       # how this call was answered, for tally()
            ok = next((a for a in reversed(trail) if a.endswith(': ok')), None)
            how = ('not_answered' if ok is None else 'with_login' if ' cookie ' in ok
                   else 'through_proxy' if ok.startswith('proxy') else 'without_login')
            for key, n in (('calls', 1), (how, 1), ('bot_checks', sum(a.endswith(': bot_check') for a in trail))):
                _TALLY[key] = _TALLY.get(key, 0) + n
        return r, blocked

    def failed(label, verdict, r):
        trail.append(f'{label}: {verdict}')
        row = {'attempt': label, 'answer': verdict, 'said': err_text(r, 240)}
        # yt-dlp tries several clients in one call and only warns about those that failed: their words are kept too.
        # "Retrying (2/3)" lines say nothing new, and a line said twice is kept once; the last ones are the clients'.
        warned = []
        for ln in (r.get('err') or '').splitlines():
            ln = ln.strip()[:190]
            if ln.lower().startswith('warning') and 'retrying (' not in ln.lower() and ln not in warned:
                warned.append(ln)
        if warned:
            row['warnings'] = warned[-5:]
        about_page = page_said(r.get('err'))
        if about_page:
            row['page'] = about_page                 # why the watch page did not come in this call
        errors.append(row)

    skip_direct = False                              # the machine's own address is in its cooldown
    if yt and blocked_now():
        trail.append('direct: skipped (cooldown)')
        if block_why() == 'tls':                     # a proxy does not change the CA
            return done({'rc': 1, 'out': '', 'err': 'tls_untrusted: no CA list on this machine trusts the certificate '
                         'presented for YouTube (cooldown)', 'timed_out': False, 'dur': 0.0}, True)
        skip_direct = True

    def routes():
        """The machine's own address, then one probed proxy after the other: (proxy | None, its name in reports)."""
        if not skip_direct:
            yield None, 'direct'
        if yt:
            for px, place in YP.candidates(cfg, lambda: t_end - time.monotonic()):
                yield px, f'proxy {place}'

    ca = ca_source(cfg)
    clients = client_order(cfg) if yt else [None]
    remembered = client_now() if yt else None
    page = {'fails': page_fails_now() if yt else False}       # the watch page cannot be fetched from this machine now
    steps = [('client', c) for c in clients]
    if yt and YC.settings(cfg).get('enabled', True) and YC.pool():
        # The step with a login comes first when a cookie was answered a short while ago, and also while the watch
        # page cannot be fetched: a call without a login is refused then, so asking it first only costs time and
        # requests.
        steps = ([('cookie', None)] + steps) if YC.preferred() or page['fails'] else (steps + [('cookie', None)])
    no_time = {'rc': 1, 'out': '', 'err': 'no time left for yt-dlp', 'timed_out': True, 'dur': 0.0}
    last, blocked = None, False

    def named_player(px):
        """The player script named to yt-dlp up front: on the machine's own address, while the watch page cannot be
        fetched there. A call that gets its page is left to yt-dlp."""
        return YPL.pin(cfg) if yt and px is None and page['fails'] else None

    def once(px, ca_now, client, cookie=None, skip_page=False, player=None):
        args = (['--proxy', px] if px else []) + youtube_args(client, skip_page, player) + list(extra) + [url]
        r = C.run(cli(cfg, args, ca_now, cookie, plain=yt, agent=agent), max(3.0, t_end - time.monotonic()))
        r['err'] = C.scrub(r['err'])
        if yt and px is None and not skip_page:      # what this machine's own address gets for the watch page
            if PAGE_MARK in r['err'].lower():
                page['fails'] = True
                note_page(cfg, True)
            elif page['fails'] and r['rc'] == 0 and not r['timed_out']:
                page['fails'] = False
                note_page(cfg, False)
        return r

    def ask(px, client, cookie=None, skip_page=False, player=None):
        """One answer; the other CA list is tried when the first is not trusted. → (result, nothing is trusted)"""
        nonlocal ca
        r = once(px, ca, client, cookie, skip_page, player)
        if r['rc'] != 0 and is_cert_error(r['err']):
            other = CA_SOURCES[1 - CA_SOURCES.index(ca)]
            r2 = (once(px, other, client, cookie, skip_page, player)
                  if ca_setting(cfg) == 'auto' and t_end - time.monotonic() > 6 else None)
            if r2 is not None and not r2['timed_out'] and not is_cert_error(r2['err']):
                ca, r = other, r2                    # the other list is the one this network is trusted by
                note_ca(other)
            else:
                return r, True
        return r, False

    def with_cookie(px, via):
        """The step with a login → (label, result, nothing is trusted, the cookie that was used). A cookie that proves
        broken is retired and the next one asked. The result is None when no cookie could be used; the cookie is None
        when yt-dlp was answered after it had dropped a broken login."""
        tried = set()
        for _ in range(max(1, int(YC.settings(cfg)['tries']))):
            got = YC.pick(cfg, tried) if t_end - time.monotonic() >= 6 else None
            if not got:
                break
            ck, place = got
            tried.add(str(ck))
            label = f'{via} cookie {place}'
            tmp = YC.lease(ck)
            try:
                # With a login the watch page is not needed: when it cannot be fetched here it is not asked for at all.
                # Where calls without a login carry plain headers (plain_headers), a call with a login leaves the
                # page out from its first try and names the player: it keeps yt-dlp's own headers, with which the
                # page seldom comes on such a machine, and YouTube then answered its first request with "The page
                # needs to be reloaded" before the second try with the player named was answered (a Muse machine).
                asked = str(YC.settings(cfg).get('player_client') or '') or None
                pin = YPL.pin(cfg) if px is None else None
                no_page = px is None and (page['fails'] or bool(pin and plain_headers(cfg)))
                named = pin if no_page else None
                r, tls = ask(px, asked, tmp, skip_page=no_page, player=named)
                trouble = None if tls or r['timed_out'] or r['rc'] == 0 else player_trouble(r['err'])
                if trouble and t_end - time.monotonic() >= 12:
                    # The call ended for want of YouTube's player script. Asked once more with the same cookie (no
                    # other account is spent on it) and another player named: the pin when none was named; the
                    # player YouTube uses now when the one named got "The page needs to be reloaded".
                    other = None
                    if not named:
                        other = YPL.pin(cfg)
                    elif trouble == 'reload_page':
                        got = YPL.refresh(cfg, min(20.0, t_end - time.monotonic() - 8))
                        other = got.get('pin') if got.get('ok') and got.get('pin') != named else None
                    if other:
                        failed(label, trouble, r)
                        pace(cfg, t_end - time.monotonic())
                        label = f'{label}, player named'
                        r, tls = ask(px, asked, tmp, skip_page=px is None and (no_page or page['fails']), player=other)
            finally:
                YC.release(tmp)
            bad = None if tls else YC.broken(r['err'])
            if not bad:
                return label, r, tls, ck
            YC.retire(ck, bad)
            if r['rc'] == 0 and not r['timed_out']:
                return label, r, False, None
            failed(label, 'cookie_invalid', r)
        return None, None, False, None

    blocked = skip_direct                            # nothing answered yet, and direct is not asked at all
    downloading = '-o' in [str(x) for x in extra]    # a file is to be written, not only metadata read
    for px, via in routes():
        left = t_end - time.monotonic()
        if left < 4:
            break
        if yt:
            pace(cfg, left)
        on_route = steps if px is None or YC.settings(cfg).get('through_proxy') else [x for x in steps if x[0] != 'cookie']
        refused = False                              # nothing on this route could read YouTube
        bot_checks, bot_answer = 0, None             # … how often the bot check answered, and its last answer
        outcome = 'answer'                           # answer (about the video) | proxy_failed | no_time
        to_login = False                             # a download failed without a login: only the login step is left
        for n, (kind, client) in enumerate(on_route):
            if to_login and kind != 'cookie':
                continue
            if to_login and t_end - time.monotonic() < 6:
                break                                # no time to ask with a login: the failed download stays the answer
            if n and t_end - time.monotonic() < 6:   # not every step was taken: that is no verdict on the route
                last, refused, outcome = dict(no_time), False, 'no_time'
                trail.append(f'{via}: no time for another client')
                break
            ck = None
            if kind == 'cookie':
                label, r, tls, ck = with_cookie(px, via)
                if r is None:
                    continue                         # no cookie could be used: the other steps decide
            else:
                label = via if client is None else f'{via} {client}'
                r, tls = ask(px, client, player=named_player(px))
            if tls:
                failed(label, 'tls_untrusted', r)
                if yt:
                    note_block(cfg, 'tls')
                return done(r, yt)
            last = r
            if r['rc'] == 0 and not r['timed_out']:
                if kind == 'cookie':
                    if ck is not None:
                        YC.note_works(cfg)           # cookies are asked first for a while
                else:
                    if clients.index(client):
                        note_client(client)          # asked first from now on
                    if steps[0][0] == 'cookie' and px is None:
                        YC.forget()                  # a call without a login is answered again
                trail.append(f'{label}: ok')
                return done(r, False)
            if yt and is_block(r['err']):
                r['said'] = block_line(r['err'])     # the refusal itself, not an error that only followed from it
                # "The page needs to be reloaded" is no bot check: the request carried no valid signature timestamp
                reload_page = RELOAD_MARK in r['said'].lower()
                failed(label, 'reload_page' if reload_page else 'bot_check', r)
                if kind == 'cookie' and reload_page:
                    YC.forget()                      # the account is not at fault and does not rest
                elif ck is not None:
                    YC.rest(ck, cfg)                 # the IP's doing, not the account's: no other account is spent
                elif kind == 'client' and client and client == remembered and px is None:
                    note_client(None)                # it came first because it was answered once; it no longer is
                refused, bot_checks, bot_answer = True, bot_checks + 1, r
                continue
            if kind == 'cookie':
                YC.forget()                          # a login did not help: the clients come first again
            if yt and not r['timed_out'] and player_trouble(r['err']) == 'no_player':
                failed(label, 'no_player', r)        # yt-dlp broke for want of the player script: no word on the video
                refused = True
                continue
            if px is not None and (r['timed_out'] or YP.is_conn_error(r['err'])):
                failed(label, 'proxy_error', r)      # the proxy let the call down: no word about YouTube or the video
                outcome = 'proxy_failed'
                break
            if kind == 'cookie' and not r['timed_out'] and YC.no_formats(r['err']):
                failed(label, 'no_formats', r)       # with a login YouTube offered nothing this machine can take
                refused = True
                continue
            if yt and len(on_route) > 1 and not r['timed_out'] and is_client_error(r['err']):
                failed(label, 'client_error', r)     # this client broke: it says nothing about the video
                refused = True
                continue
            failed(label, 'timeout' if r['timed_out'] else 'error', r)
            refused = False                          # an answer about this video, not about this machine
            if (yt and kind == 'client' and downloading and not r['timed_out']
                    and any(k == 'cookie' for k, _c in on_route[n + 1:])):
                to_login = True                      # … unless a login gets what this call could not download
                continue
            break
        if outcome == 'proxy_failed':
            YP.rest(cfg, px, 'connection')
            continue                                 # the next proxy
        if outcome == 'no_time':
            break
        if not (refused and bot_checks):             # clients that all broke are yt-dlp's trouble, not a refused IP
            blocked = False
            break
        blocked, last = True, bot_answer             # what the bot check said, not what a broken client said after it
        if px is None:
            note_block(cfg)
        else:
            YP.rest(cfg, px, 'refused')              # YouTube refuses this proxy's address too
    if last is None and skip_direct:
        why = ('YouTube is blocking this IP (cooldown) and no proxy is configured' if not YP.lines()
               else 'YouTube is blocking this IP (cooldown) and no proxy of <state>/proxies.txt can be used right now')
        last = {'rc': 1, 'out': '', 'err': why, 'timed_out': False, 'dur': 0.0}
    return done(last if last is not None else dict(no_time), blocked)


_LAST = {}
_TALLY = {}


def tally():
    """What the YouTube calls of this process came to so far, as counts. `calls`: things asked of YouTube (the
    metadata of a video, a section, a whole video), each counted once however many steps it took. Of those:
    `without_login`, `with_login` (the answer needed an account cookie), `through_proxy`, `not_answered`.
    `bot_checks`: how often the bot check refused a step on the way. A shot adds these up over its steps
    (shotstate.Step) and reports them in its result, so that one can see how much the accounts are used."""
    return dict(_TALLY)


def last_call():
    """'attempts', 'errors' and 'blocked' of the most recent call(): for a caller that only got (path, error, blocked)."""
    return dict(_LAST)


# ------------------------------------------------------------------ metadata
def info_path(key):
    return stock.info_path(key)


def info(url, key, timeout, cfg):
    """Metadata of one video, no download, cached per video. → (info | None, error | None, blocked)
    A stock clip has its metadata in that cache from the search on (smflib/stock.py): no site is asked for it."""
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


def sub_tracks(j):
    """English subtitle tracks to try, best first, as [(vtt url, kind)]: the uploader's, then the automatic ones.
    Only tracks in the video's own English; a translation into English only when there is no other.

    A video with dubbed audio tracks lists under `en` the automatic captions of every dub, each translated into
    English (`lang=ar&tlang=en`, …), ahead of its own English ones. YouTube answers such a translated track with
    HTTP 429 while the video's own track comes at once (seen 2026-12-03 on a Windows machine and a Muse machine;
    taking the first `en` entry made the subtitles of those videos "unavailable")."""
    own, translated, seen = [], [], set()
    for kind in ('subtitles', 'automatic_captions'):
        tracks = j.get(kind) or {}
        # `en-orig` is what was spoken, as the captioner heard it: before `en`, which may be a rewording
        for lang in sorted((k for k in tracks if k == 'en' or k.startswith('en-')), key=lambda k: k != 'en-orig'):
            for f in tracks[lang] or []:
                if f.get('ext') != 'vtt' or not f.get('url'):
                    continue
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(str(f['url'])).query)
                spoken, into = (q.get('lang') or [''])[0].lower(), (q.get('tlang') or [''])[0].lower()
                if (kind, spoken, into) in seen:       # the same track under two names (`en` and `en-orig`)
                    continue
                seen.add((kind, spoken, into))
                (translated if into else own).append((f['url'], kind))
    return own or translated[:1]


def sub_track(j):
    """The first of sub_tracks(): → (vtt url, kind) or (None, None)"""
    return next(iter(sub_tracks(j)), (None, None))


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
    direct = searx.video_key(url)[0]
    if stock.files(direct):                          # a stock clip: its file is fetched whole and cut here
        path, err = stock.section(direct, a, b, height, out, timeout, cfg)
        return path, err, False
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
    if stock.files(key):                             # a stock clip: one of its renditions, straight from its server
        path, err = stock.fetch(key, height, timeout, cfg)
        return path, err, False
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
