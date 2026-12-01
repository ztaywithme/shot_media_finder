#!/usr/bin/env python3
"""patch_ddg.py: let SearXNG's DuckDuckGo images / videos engines read the vqd token from an HTTP 202 answer.

  patch_ddg.py [path/to/searxng-src]

DuckDuckGo often answers the token request with HTTP 202 (a bot check) while the body still holds a usable
vqd="…". fetch_vqd() in searx/engines/duckduckgo_extra.py only reads the body on HTTP 200, so the next request goes out
with an empty token and gets HTTP 403. This changes the one condition to accept 200 or 202 and logs a warning on 202.
A longer timeout does not help with this.

The patch is applied only when the function still has the exact line it was written for; otherwise nothing is
touched and the script says so (exit 2). Exit 0: patched now or already patched. The original is kept as *.smf-orig.
"""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import sys

OLD = re.compile(r'^(?P<ind>[ \t]+)if resp\.status_code == 200:[ \t]*$')
DONE = 'resp.status_code in (200, 202)'


def patch(text):
    """→ (new text, status) with status in patched | already | not_found."""
    lines = text.split('\n')
    start = next((i for i, ln in enumerate(lines) if re.match(r'^def fetch_vqd\(', ln)), None)
    if start is None:
        return text, 'not_found'
    end = next((i for i in range(start + 1, len(lines)) if re.match(r'^(def |class )', lines[i])), len(lines))
    if any(DONE in ln for ln in lines[start:end]):
        return text, 'already'
    for i in range(start, end):
        m = OLD.match(lines[i])
        if m:
            ind = m.group('ind')
            lines[i:i + 1] = [
                f'{ind}if resp.status_code in (200, 202):',
                f'{ind}    if resp.status_code == 202:',
                f'{ind}        logger.warning("vqd: HTTP 202 from duckduckgo.com (bot check), reading vqd from the body")',
            ]
            return '\n'.join(lines), 'patched'
    return text, 'not_found'


def main():
    src = pathlib.Path(os.path.expanduser(sys.argv[1] if len(sys.argv) > 1 else '~/workspace/searxng-test/searxng-src'))
    path = src / 'searx' / 'engines' / 'duckduckgo_extra.py'
    if not path.exists():
        print(f'patch_ddg: {path} not found')
        return 2
    old = path.read_text(encoding='utf-8')
    new, status = patch(old)
    if status == 'patched':
        backup = path.with_name(path.name + '.smf-orig')
        if not backup.exists():
            shutil.copyfile(path, backup)
        try:
            compile(new, str(path), 'exec')
        except SyntaxError as e:
            print(f'patch_ddg: the patched file would not compile ({e}); nothing changed')
            return 2
        path.write_text(new, encoding='utf-8')
        print('patch_ddg: patched fetch_vqd (HTTP 200 or 202). Restart SearXNG.')
        return 0
    if status == 'already':
        print('patch_ddg: already patched')
        return 0
    print('patch_ddg: fetch_vqd no longer has the line this patch was written for; nothing changed. '
          'Check whether upstream fixed HTTP 202 handling before editing by hand.')
    return 2


if __name__ == '__main__':
    sys.exit(main())
