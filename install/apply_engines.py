#!/usr/bin/env python3
"""apply_engines.py: make the SearXNG instance match config/engines.yml.

  apply_engines.py            on/off state of the listed engines + per-engine timeouts
  apply_engines.py --base     also port 8888, bind 127.0.0.1, limiter off, a random secret_key, formats html/json/csv/rss
  apply_engines.py --check    change nothing; compare the live registry with the lists

settings.yml is edited line by line (comments and every other setting stay as they are). The edited text is parsed and
checked before it replaces the file; a backup is kept. When the file changed, SearXNG is restarted and the live
registry (/config) is compared name by name. PASS only when every listed engine exists and has the wanted state.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import secrets
import shutil
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'scripts'))
from smflib import common as C          # noqa: E402

ITEM = re.compile(r'^(\s*)- name:\s*(.+?)\s*(?:#.*)?$')


def _unquote(s):
    s = s.strip()
    return s[1:-1] if len(s) >= 2 and s[0] == s[-1] and s[0] in '"\'' else s


def _indent(line):
    return len(line) - len(line.lstrip(' '))


def top_section(lines, name):
    """→ (first line after `name:`, end) of a top-level section, or None."""
    start = next((i for i, ln in enumerate(lines) if re.match(rf'^{re.escape(name)}:\s*(#.*)?$', ln)), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if lines[i][:1] not in ('', ' ', '#', '\t') and lines[i].strip()),
               len(lines))
    return start + 1, end


def set_scalar(text, section, key, literal):
    """`key: literal` directly under a top-level section → (text, changed). Inserted when the key is missing."""
    lines = text.split('\n')
    sec = top_section(lines, section)
    if sec is None:
        return text.rstrip('\n') + f'\n\n{section}:\n  {key}: {literal}\n', True
    a, b = sec
    body = [i for i in range(a, b) if lines[i].strip() and not lines[i].lstrip().startswith('#')]
    base = min((_indent(lines[i]) for i in body), default=2)
    for i in body:
        if _indent(lines[i]) == base and re.match(rf'^\s*{re.escape(key)}:(\s|$)', lines[i]):
            new = f"{' ' * base}{key}: {literal}"
            if lines[i].split('#')[0].rstrip() == new:
                return text, False
            lines[i] = new
            return '\n'.join(lines), True
    lines.insert(a, f"{' ' * base}{key}: {literal}")
    return '\n'.join(lines), True


def set_formats(text, formats):
    """search.formats as a block list → (text, changed)."""
    lines = text.split('\n')
    sec = top_section(lines, 'search')
    if sec is None:
        return text, False
    a, b = sec
    for i in range(a, b):
        m = re.match(r'^(\s+)formats:\s*(.*)$', lines[i])
        if not m or lines[i].lstrip().startswith('#'):
            continue
        ind = m.group(1)
        j = i + 1
        while j < b and re.match(r'^\s+- ', lines[j]) and _indent(lines[j]) > len(ind):
            j += 1
        new = [f'{ind}formats:'] + [f'{ind}  - {f}' for f in formats]
        if lines[i:j] == new:
            return text, False
        lines[i:j] = new
        return '\n'.join(lines), True
    return text, False


def engine_block(lines, name):
    """→ (index of the `- name:` line, end of the block, indent of the item) for an active (not commented) engine."""
    sec = top_section(lines, 'engines')
    if sec is None:
        return None
    a, b = sec
    for i in range(a, b):
        m = ITEM.match(lines[i])
        if not m or _unquote(m.group(2)) != name:
            continue
        ind = len(m.group(1))
        j = i + 1
        while j < b:
            ln = lines[j]
            if ln.strip() and not ln.lstrip().startswith('#') and _indent(ln) <= ind:
                break
            j += 1
        return i, j, ind
    return None


def engine_keys(lines, blk):
    i, j, ind = blk
    out = {}
    for k in range(i + 1, j):
        m = re.match(rf'^ {{{ind + 2}}}([A-Za-z_]+):\s*(.*?)\s*(?:#.*)?$', lines[k])
        if m and not lines[k].lstrip().startswith('#'):
            out[m.group(1)] = (k, m.group(2))
    return out


def set_engine_key(text, name, key, literal):
    """→ (text, changed, found)."""
    lines = text.split('\n')
    blk = engine_block(lines, name)
    if blk is None:
        return text, False, False
    i, _j, ind = blk
    keys = engine_keys(lines, blk)
    new = f"{' ' * (ind + 2)}{key}: {literal}"
    if key in keys:
        k, val = keys[key]
        if val == str(literal):
            return text, False, True
        lines[k] = new
    else:
        lines.insert(i + 1, new)
    return '\n'.join(lines), True, True


def engine_states(text):
    """Parsed view of the engines list → {name: {'disabled': bool, 'inactive': bool, 'timeout': x}}."""
    import yaml
    out = {}
    for e in (yaml.safe_load(text) or {}).get('engines') or []:
        if isinstance(e, dict) and e.get('name'):
            out[e['name']] = {'disabled': bool(e.get('disabled', False)), 'inactive': bool(e.get('inactive', False)),
                              'timeout': e.get('timeout')}
    return out


def plan_edits(text, sx, base=False):
    """Apply every wanted setting to the text → (new text, wanted {name: disabled}, names missing from the file)."""
    want = {}
    for key, disabled in (('images_on', False), ('videos_on', False), ('images_off', True), ('videos_off', True)):
        for name in sx.get(key) or []:
            want[name] = disabled
    missing = []
    for name, disabled in want.items():
        text, _ch, found = set_engine_key(text, name, 'disabled', 'true' if disabled else 'false')
        if not found:
            missing.append(name)
    for name, sec in (sx.get('engine_timeouts') or {}).items():
        text, _ch, _found = set_engine_key(text, name, 'timeout', sec)
    if base:
        text, _ = set_scalar(text, 'server', 'port', 8888)
        text, _ = set_scalar(text, 'server', 'bind_address', '"127.0.0.1"')
        text, _ = set_scalar(text, 'server', 'limiter', 'false')
        if re.search(r'^\s+secret_key:\s*"?ultrasecretkey"?', text, re.M):
            text, _ = set_scalar(text, 'server', 'secret_key', f'"{secrets.token_hex(32)}"')
        text, _ = set_formats(text, ['html', 'json', 'csv', 'rss'])
    return text, want, missing


def validate(text, want, missing, sx):
    """The edited text must parse and say what was asked → list of problems."""
    try:
        st = engine_states(text)
    except Exception as e:  # noqa: BLE001
        return [f'edited settings do not parse: {type(e).__name__}: {e}'[:200]]
    bad = [f'{n}: disabled={st[n]["disabled"]}' for n, dis in want.items() if n in st and st[n]['disabled'] != dis]
    bad += [f'{n}: not found after edit' for n in want if n not in st and n not in missing]
    for n, sec in (sx.get('engine_timeouts') or {}).items():
        if n in st and st[n]['timeout'] != sec:
            bad.append(f'{n}: timeout={st[n]["timeout"]}')
    return bad


def live_registry(url, wait_s=30):
    t_end = time.monotonic() + wait_s
    last = None
    while time.monotonic() < t_end:
        try:
            data, _u, _ct = C.http_get(url.rstrip('/') + '/config', timeout=5, max_bytes=8_000_000)
            return {e.get('name'): bool(e.get('enabled')) for e in json.loads(data.decode('utf-8', 'replace')).get('engines') or []}
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2)
    raise RuntimeError(f'SearXNG does not answer at {url}: {last}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--base', action='store_true')
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--settings')
    ap.add_argument('--no-restart', action='store_true')
    args = ap.parse_args()

    cfg = C.config()
    sx = cfg['searxng']
    path = pathlib.Path(os.path.expanduser(args.settings or os.environ.get('SEARXNG_SETTINGS_PATH')
                                           or str(pathlib.Path(sx['dir']) / 'settings.yml')))
    if not path.exists():
        C.emit({'ok': False, 'error': 'settings_not_found', 'path': str(path),
                'hint': 'Run install/install_searxng.sh first, or pass --settings.'}, 1)
    old = path.read_text(encoding='utf-8')
    new, want, missing = plan_edits(old, sx, base=args.base)
    report = {'settings_file': str(path), 'listed': len(want), 'missing_from_settings': sorted(missing)}
    before = engine_states(old)
    after = engine_states(new) if not args.check else before
    report['changed_engines'] = sorted(n for n in want if n in before and n in after
                                       and before[n]['disabled'] != after[n]['disabled'])
    report['inactive_in_settings'] = sorted(n for n, dis in want.items() if not dis and after.get(n, {}).get('inactive'))

    if not args.check and new != old:
        problems = validate(new, want, missing, sx)
        if problems:
            C.emit(dict(report, ok=False, error='edit_rejected', problems=problems,
                        hint='settings.yml was not changed.'), 1)
        shutil.copyfile(path, path.with_name(path.name + '.smf-backup'))
        tmp = path.with_name(path.name + '.smf-new')
        tmp.write_text(new, encoding='utf-8')
        os.replace(tmp, path)
        report['settings_changed'] = True
        if not args.no_restart:
            r = C.run(['bash', str(C.SKILL_DIR / 'install' / 'searxng_start.sh'), '--restart'], 90, env=C.searxng_env(cfg))
            report['restart'] = 'ok' if r['rc'] == 0 else C.tail(r['err'] or r['out'], 200)
    else:
        report['settings_changed'] = False

    if args.no_restart and not args.check:
        C.emit(dict(report, ok=True, verified=False))
    try:
        live = live_registry(sx['url'], wait_s=8)
    except Exception:  # noqa: BLE001
        # SearXNG is simply not running (a replaced VM keeps the files, not the processes): start it, then ask again
        r = C.run(['bash', str(C.SKILL_DIR / 'install' / 'searxng_start.sh')], 90, env=C.searxng_env(cfg))
        report['started'] = 'ok' if r['rc'] == 0 else C.tail(r['err'] or r['out'], 200)
        try:
            live = live_registry(sx['url'], wait_s=40)
        except Exception as e:  # noqa: BLE001
            C.emit(dict(report, ok=False, error='registry_unreachable', detail=str(e)[:200]), 1)
    on = sorted(n for n, dis in want.items() if not dis and live.get(n) is True)
    off = sorted(n for n, dis in want.items() if dis and live.get(n) is False)
    absent = sorted(n for n in want if n not in live)
    wrong = sorted(n for n, dis in want.items() if n in live and live[n] == dis)
    want_on = sum(1 for dis in want.values() if not dis)
    report.update(registry={'on': len(on), 'off': len(off), 'want_on': want_on, 'want_off': len(want) - want_on,
                            'missing_from_registry': absent, 'wrong_state': wrong},
                  result='PASS' if not absent and not wrong else 'FAIL')
    C.emit(dict(report, ok=report['result'] == 'PASS'), 0 if report['result'] == 'PASS' else 1)


if __name__ == '__main__':
    main()
