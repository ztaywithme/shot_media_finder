#!/usr/bin/env python3
"""yt-dlp, started with some of its default request headers left out or replaced:

    python ytdlp_run.py --smf-headers '{"drop": ["Sec-Fetch-Mode"], "set": {"Accept": "*/*"}}' [yt-dlp's arguments]

Why: on a Muse machine the watch page came with two plain headers and not with yt-dlp's defaults (ytpages.py).
yt-dlp's command line can replace a default header (--add-headers) but cannot leave one out. This edits yt-dlp's
table of defaults before yt-dlp reads it, then runs yt-dlp's own command line: nothing of yt-dlp is changed, and
without --smf-headers it is `python -m yt_dlp`.

A header yt-dlp's extractor sets on a request itself is not touched: the User-Agent of a player client that has one
of its own (tv_samsung, web_embedded, ...). The watch page is asked as the web client, which has none in yt-dlp
2026.11.23: its User-Agent is the one of the defaults.
"""
import json
import os
import sys


def edit(table, spec):
    """Leave out the headers of spec['drop'], then set those of spec['set']. → table"""
    for name in (spec or {}).get('drop') or []:
        table.pop(str(name), None)
    for name, value in ((spec or {}).get('set') or {}).items():
        table[str(name)] = str(value)
    return table


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    spec = {}
    if argv[:1] == ['--smf-headers']:
        spec, argv = json.loads(argv[1]), argv[2:]
    # run as a file, this folder is first on the module path: nothing of the skill may stand in for a module yt-dlp imports
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.getcwd()) != here]
    from yt_dlp.utils.networking import std_headers
    edit(std_headers, spec)
    import yt_dlp
    yt_dlp.main(argv)


if __name__ == '__main__':
    main()
