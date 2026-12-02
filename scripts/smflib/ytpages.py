#!/usr/bin/env python3
"""The watch page, asked through yt-dlp's own network code in several forms. Run as a file by doctor.py full:

    python ytpages.py --url URL [--ca system|certifi] [--timeout 12] [--ua UA] [--gap 1.0] [--all]

Why: on a Muse machine (2026-12-02) plain HTTP got the watch page (1.4 MB in 1.3 s) while yt-dlp, seconds later, did
not: the machine's proxy closed the connection. Without that page a call without a login gets "Sign in to confirm
you're not a bot", so every YouTube call there has to carry an account cookie. The page is not closed to every
program, then; this asks it the way yt-dlp does and changes one thing at a time to see what the difference is.

No login. One request per form, and nothing but the page is asked:

  as_ytdlp        what yt-dlp's YouTube extractor sends: the address with bpctr and has_verified added, yt-dlp's
                  browser headers, its consent and PREF cookies, through the HTTP handler yt-dlp prefers
  legacy_handler  the same through yt-dlp's urllib handler (--compat-options prefer-legacy-http-handler)
  plain_address   without the two added parameters
  plain_headers   with two plain headers (User-Agent, Accept) instead of yt-dlp's browser set
  no_cookies      without the consent and PREF cookies
  as_ytdlp_again  the first form once more: a page that comes now was dropped by chance, not for its form

The other forms are asked only when the first one fails (--all: always). An address on this machine is never asked
through a proxy. Prints one JSON object on its last line; no part of a proxy address or a cookie is in it.
"""
import argparse
import json
import sys
import time
import urllib.parse

ADDED = {'bpctr': '9999999999', 'has_verified': '1'}       # what yt-dlp adds to the watch address
VARIANTS = ('legacy_handler', 'plain_address', 'plain_headers', 'no_cookies')


def make(args, legacy=False, cookies=True, plain_headers=False):
    from yt_dlp import YoutubeDL
    compat = (['no-certifi'] if args.ca == 'system' else []) + (['prefer-legacy-http-handler'] if legacy else [])
    opts = {'quiet': True, 'no_warnings': True, 'socket_timeout': args.timeout, 'compat_opts': compat}
    if urllib.parse.urlsplit(args.url).hostname in ('127.0.0.1', 'localhost', '::1'):
        opts['proxy'] = ''
    ydl = YoutubeDL(opts)
    if plain_headers:                                # before the first request: the handlers copy this once
        head = ydl.params['http_headers']
        for k in list(head):
            del head[k]
        head.update({'User-Agent': args.ua, 'Accept': '*/*'})
    if cookies:
        ydl.get_info_extractor('Youtube').initialize()             # sets the consent and PREF cookies; asks nothing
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


def run(args):
    try:
        from yt_dlp.version import __version__ as version
        first = make(args)
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'error': f'yt-dlp cannot be used from this Python: {type(e).__name__}: {e}'[:220]}
    have = handlers(first)
    preferred = 'Requests' if have and 'Requests' in have else 'Urllib'
    forms = {'as_ytdlp': ask(first, args.url, ADDED)}
    out = {'ok': True, 'yt_dlp': version, 'handlers': have, 'http_handler': preferred, 'forms': forms}
    if forms['as_ytdlp']['ok'] and not args.all:
        return out
    todo = {
        'legacy_handler': lambda: ask(make(args, legacy=True), args.url, ADDED),
        'plain_address': lambda: ask(make(args), args.url),
        'plain_headers': lambda: ask(make(args, plain_headers=True), args.url, ADDED),
        'no_cookies': lambda: ask(make(args, cookies=False), args.url, ADDED),
        'as_ytdlp_again': lambda: ask(make(args), args.url, ADDED),
    }
    for name, form in todo.items():
        if name == 'legacy_handler' and preferred == 'Urllib':
            forms[name] = {'skipped': 'urllib is the handler this yt-dlp uses anyway'}
            continue
        time.sleep(max(0.0, args.gap))
        try:
            forms[name] = form()
        except Exception as e:  # noqa: BLE001
            forms[name] = {'ok': False, 'error': f'{type(e).__name__}: {e}'[:220]}
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--url', required=True)
    ap.add_argument('--ca', default='system', choices=['system', 'certifi'])
    ap.add_argument('--timeout', type=float, default=12.0)
    ap.add_argument('--ua', default='Mozilla/5.0')
    ap.add_argument('--gap', type=float, default=1.0, help='seconds between two forms')
    ap.add_argument('--all', action='store_true', help='ask every form even when the first one is answered')
    args = ap.parse_args()
    sys.stdout.write('\n' + json.dumps(run(args)) + '\n')


if __name__ == '__main__':
    main()
