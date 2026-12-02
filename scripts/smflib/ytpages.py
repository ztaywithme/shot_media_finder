#!/usr/bin/env python3
"""The watch page, asked through yt-dlp's own network code with one header changed at a time. Run as a file by
doctor.py full:

    python ytpages.py --url URL [--ca system|certifi] [--timeout 10] [--ua UA] [--gap 1.0] [--all]

Why: on a Muse machine (2026-12-02) the watch page came with two plain headers and not with the headers yt-dlp sends.
Five requests with yt-dlp's set were cut off by the machine's proxy in the same ten seconds in which one with only
User-Agent and Accept was answered, as plain HTTP was just before. yt-dlp's HTTP handler, the two parameters it adds
to the address and its consent and PREF cookies made no difference there. Without that page a call without a login
gets "Sign in to confirm you're not a bot", so every YouTube call there has to carry an account cookie. This asks
which of yt-dlp's headers it is.

No login. One request per form, nothing but the page is asked, each with yt-dlp's address parameters and cookies:

  as_ytdlp              what yt-dlp's YouTube extractor sends for this page: its default headers (User-Agent, Accept
                        for HTML, Accept-Language, Sec-Fetch-Mode: navigate). The page is asked as the web client,
                        which has no User-Agent of its own in yt-dlp 2026.11.23; were it to get one, that is sent
  plain_headers         two headers: the skill's User-Agent and Accept: */*
  plain_plus_<header>   the two plain headers and one of yt-dlp's: sec_fetch_mode, accept_language, accept (yt-dlp's
                        in place of */*), user_agent (yt-dlp's in place of the skill's)
  ytdlp_minus_<header>  yt-dlp's headers without that one (accept: */* instead; user_agent: the skill's instead)
  plain_headers_again   the plain form once more: answers that change while asking say nothing about a header
  as_ytdlp_again        the first form once more

The other forms are asked only when the first one fails (--all: always, as doctor.py does). When all were asked,
first_hop follows: the same request with yt-dlp's headers, then with the plain ones, sent with plain urllib and no
redirect followed. It shows the first answer itself (a 302 to a "sorry" page, say), which yt-dlp never reports.

An address on this machine is never asked through a proxy. Prints one JSON object on its last line; no part of a
proxy address or a cookie is in it.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ADDED = {'bpctr': '9999999999', 'has_verified': '1'}       # what yt-dlp adds to the watch address
NAMES = {'sec_fetch_mode': 'Sec-Fetch-Mode', 'accept_language': 'Accept-Language', 'accept': 'Accept',
         'user_agent': 'User-Agent'}


def page_agent():
    """The User-Agent yt-dlp's YouTube extractor sets on the watch page request itself: that of its web client, when
    that client has one (in yt-dlp 2026.11.23 it has none). None = the User-Agent of yt-dlp's defaults is sent."""
    try:
        from yt_dlp.extractor.youtube._base import INNERTUBE_CLIENTS
        return str(INNERTUBE_CLIENTS['web']['INNERTUBE_CONTEXT']['client']['userAgent'])
    except Exception:  # noqa: BLE001
        return None


def header_sets(ua):
    """→ (yt-dlp's headers for the watch page, the two plain ones), each by the short names of NAMES"""
    from yt_dlp.utils.networking import std_headers
    theirs = {k: std_headers.get(v) for k, v in NAMES.items()}
    theirs['user_agent'] = page_agent() or theirs['user_agent']
    return theirs, {'user_agent': ua, 'accept': '*/*'}


def forms_of(theirs, plain):
    """Every form as the headers it sends, in the order asked: {form: {short name: value}}"""
    out = {'as_ytdlp': dict(theirs), 'plain_headers': dict(plain)}
    for h in NAMES:
        if theirs.get(h):
            out[f'plain_plus_{h}'] = {**plain, h: theirs[h]}
    for h in NAMES:
        if theirs.get(h):
            out[f'ytdlp_minus_{h}'] = {**{k: v for k, v in theirs.items() if k != h},
                                       **({h: plain[h]} if plain.get(h) else {})}
    out['plain_headers_again'] = dict(plain)
    out['as_ytdlp_again'] = dict(theirs)
    return {name: {k: v for k, v in heads.items() if v} for name, heads in out.items()}


def named(heads):
    return {NAMES[k]: v for k, v in heads.items() if v}


def make(args, heads):
    from yt_dlp import YoutubeDL
    opts = {'quiet': True, 'no_warnings': True, 'socket_timeout': args.timeout,
            'compat_opts': ['no-certifi'] if args.ca == 'system' else []}
    if urllib.parse.urlsplit(args.url).hostname in ('127.0.0.1', 'localhost', '::1'):
        opts['proxy'] = ''
    ydl = YoutubeDL(opts)
    table = ydl.params['http_headers']               # before the first request: the handlers copy this once
    for k in list(table):
        del table[k]
    table.update(named(heads))
    ydl.get_info_extractor('Youtube').initialize()   # sets the consent and PREF cookies; asks nothing
    return ydl


def handlers(ydl):
    try:
        return sorted(ydl._request_director.handlers)
    except Exception:  # noqa: BLE001
        return None


def ask(ydl, url, query=None):
    from yt_dlp.networking import Request
    t0, row = time.monotonic(), {}
    try:
        resp = ydl.urlopen(Request(url, query=query))
        try:
            body = resp.read()
        finally:
            resp.close()
        row = {'ok': True, 'status': resp.status, 'bytes': len(body), 'watch_page': b'ytInitialPlayerResponse' in body}
        host = urllib.parse.urlsplit(resp.url).hostname
        if host != urllib.parse.urlsplit(url).hostname:
            row['answered_by'] = host                # sent on to another host (a consent or "sorry" page)
    except Exception as e:  # noqa: BLE001
        row = {'ok': False, 'error': f'{type(e).__name__}: {e}'[:220]}
        if getattr(e, 'status', None):
            row['status'] = e.status
    finally:
        try:
            ydl.close()
        except Exception:  # noqa: BLE001
            pass
    row['ms'] = int((time.monotonic() - t0) * 1000)
    return row


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):             # a redirect is not followed: it is the answer
        return None


def first_hop(url, heads, timeout):
    """The watch page request with these headers, yt-dlp's address parameters and its two cookies, through plain
    urllib, no redirect followed → {'answered', 'status', 'to': host and path a redirect names, 'ms'}"""
    full = url + ('&' if '?' in url else '?') + urllib.parse.urlencode(ADDED)
    req = urllib.request.Request(full, headers={**named(heads), 'Cookie': 'PREF=hl=en&tz=UTC; SOCS=CAI'})
    local = urllib.parse.urlsplit(url).hostname in ('127.0.0.1', 'localhost', '::1')
    opener = urllib.request.build_opener(_Stay, *([urllib.request.ProxyHandler({})] if local else []))
    t0 = time.monotonic()
    try:
        with opener.open(req, timeout=timeout) as resp:
            row = {'answered': True, 'status': resp.status}
    except urllib.error.HTTPError as e:
        row = {'answered': True, 'status': e.code}
        to = e.headers.get('Location') if e.headers else None
        if to:
            there = urllib.parse.urlsplit(urllib.parse.urljoin(full, to))
            row['to'] = (there.hostname or '') + there.path
        e.close()
    except Exception as e:  # noqa: BLE001
        row = {'answered': False, 'error': f'{type(e).__name__}: {e}'[:220]}
    row['ms'] = int((time.monotonic() - t0) * 1000)
    return row


def run(args):
    try:
        from yt_dlp.version import __version__ as version
        theirs, plain = header_sets(args.ua)
        todo = forms_of(theirs, plain)
        first = make(args, todo['as_ytdlp'])
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'error': f'yt-dlp cannot be used from this Python: {type(e).__name__}: {e}'[:220]}
    have = handlers(first)
    forms = {'as_ytdlp': ask(first, args.url, ADDED)}
    out = {'ok': True, 'yt_dlp': version, 'handlers': have,
           'http_handler': 'Requests' if have and 'Requests' in have else 'Urllib',
           # where the page's User-Agent comes from: yt-dlp's defaults (ytdlp_run.py can change it), or the extractor
           'agent_from': 'extractor' if page_agent() else 'defaults',
           'headers': {'ytdlp': named(theirs), 'plain': named(plain)}, 'forms': forms}
    if forms['as_ytdlp']['ok'] and not args.all:
        return out
    for name, heads in list(todo.items())[1:]:
        time.sleep(max(0.0, args.gap))
        try:
            forms[name] = ask(make(args, heads), args.url, ADDED)
        except Exception as e:  # noqa: BLE001
            forms[name] = {'ok': False, 'error': f'{type(e).__name__}: {e}'[:220]}
    out['first_hop'] = {}
    for name, heads in (('ytdlp', theirs), ('plain', plain)):
        time.sleep(max(0.0, args.gap))
        out['first_hop'][name] = first_hop(args.url, heads, args.timeout)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--url', required=True)
    ap.add_argument('--ca', default='system', choices=['system', 'certifi'])
    ap.add_argument('--timeout', type=float, default=10.0)
    ap.add_argument('--ua', default='Mozilla/5.0')
    ap.add_argument('--gap', type=float, default=1.0, help='seconds between two forms')
    ap.add_argument('--all', action='store_true', help='ask every form even when the first one is answered')
    args = ap.parse_args()
    sys.stdout.write('\n' + json.dumps(run(args)) + '\n')


if __name__ == '__main__':
    main()
