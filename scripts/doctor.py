#!/usr/bin/env python3
"""doctor.py: is this machine ready, and how long do the steps really take here?

  doctor.py preflight   fast, run before every shot: tools, Python modules, SearXNG (started when it is down), disk
  doctor.py full        preflight + engine registry against config/engines.yml + one live query per engine group
                        + who signs TLS on this network + a YouTube probe (metadata, storyboard sheet, 5 s section).
                        Writes <state>/measured.json.

Exit code 0 when `problems` is empty, 1 otherwise. `preflight` lists what stops any shot; `full` adds what breaks a
lane (see `lanes`), and for YouTube says which layer fails: the certificate, the IP, or the download.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import socket
import ssl
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from smflib import common as C          # noqa: E402

CA_ENV = ('SSL_CERT_FILE', 'SSL_CERT_DIR', 'REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE', 'NODE_EXTRA_CA_CERTS')
PROXY_ENV = ('HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY', 'http_proxy', 'ALL_PROXY', 'all_proxy')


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
        start = C.SKILL_DIR / 'install' / 'searxng_start.sh'
        r = C.run(['bash', str(start)], 60, env=C.searxng_env(cfg))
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
    out = {'query': q, 'seconds': 0.0, 'results': 0, 'per_engine': {}, 'engines_without_results': [],
           'unresponsive_engines': [], 'not_asked_but_answered': [], 'group_seconds': {}}
    for name, engines in engine_groups(cfg, lane):
        if not engines:
            continue
        t0 = time.monotonic()
        resp = searx.query(sx['url'], q, 'videos' if lane == 'video' else 'images', engines, 40)
        dur = round(time.monotonic() - t0, 1)
        per, silent, stray = summarize_group(resp, engines, lane)
        out['group_seconds'][name] = dur
        out['seconds'] = max(out['seconds'], dur)
        out['results'] += len(resp.get('results') or [])
        out['per_engine'].update(per)
        out['engines_without_results'] += silent
        out['unresponsive_engines'] += [u for u in resp.get('unresponsive_engines') or [] if u not in out['unresponsive_engines']]
        out['not_asked_but_answered'] = sorted(set(out['not_asked_but_answered']) | set(stray))
    return out


# ------------------------------------------------------------------ TLS: who signs what this network presents?
def cert_name(rdns):
    """issuer / subject as ssl.getpeercert() gives it → 'O=…, CN=…'"""
    keep = {'organizationName': 'O', 'commonName': 'CN'}
    return ', '.join(f'{keep[k]}={v}' for rdn in rdns or () for k, v in rdn if k in keep) or None


def _handshake(host, ctx, timeout=6):
    with socket.create_connection((host, 443), timeout=timeout) as raw:
        with ctx.wrap_socket(raw, server_hostname=host) as s:
            return s.getpeercert(), s.getpeercert(binary_form=True)


def _issuer_unverified(host):
    """Who signed a certificate that no list trusts. Handshake only: nothing is sent, nothing received is trusted."""
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        _cert, der = _handshake(host, ctx)
        pem = C.cache_dir('doctor') / 'peer.pem'
        pem.write_text(ssl.DER_cert_to_PEM_cert(der), encoding='ascii')
        return cert_name(ssl._ssl._test_decode_cert(str(pem)).get('issuer'))   # noqa: SLF001
    except Exception:  # noqa: BLE001
        return None


def tls_host(host, certifi_file):
    """Does each CA list trust what this network presents for `host`?"""
    out = {}
    lists = (('system', ssl.create_default_context),
             ('certifi', (lambda: ssl.create_default_context(cafile=certifi_file)) if certifi_file else None))
    for label, make in lists:
        if make is None:
            out[label] = 'certifi is not installed'
            continue
        try:
            cert, _der = _handshake(host, make())
            out[label] = 'ok'
            out.setdefault('issuer', cert_name(cert.get('issuer')))
        except ssl.SSLCertVerificationError as e:
            out[label] = f'untrusted: {e.verify_message}'
        except Exception as e:  # noqa: BLE001
            out[label] = f'{type(e).__name__}: {e}'[:120]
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
def youtube_probe(cfg):
    from smflib import ff, storyboard as SB, ytdlp as Y
    url = cfg['doctor']['test_video_url']
    out, timing = {'url': url}, {}
    tmp = C.cache_dir('doctor')
    for p in tmp.glob('*'):
        p.unlink(missing_ok=True)
    if Y.block_why() == 'tls':
        (C.state_dir() / 'yt_block.json').unlink(missing_ok=True)       # not a rate limit: test it again now
    t0 = time.monotonic()
    r, blocked = Y.call(url, ['-J', '--skip-download'], 60, cfg)
    timing['video_meta'] = round(time.monotonic() - t0, 1)
    out['ca_certs'] = Y.ca_source(cfg)
    if r['rc'] != 0 or r['timed_out']:
        out.update(metadata=False, blocked=blocked, detail=Y.err_text(r, 500))
        return out, timing
    j = json.loads(r['out'])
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
    if path:
        out['section_probe'] = ff.probe(path)
    return out, timing


def youtube_problem(y):
    """One sentence when the video lane cannot use YouTube from this machine, else None."""
    if not y.get('metadata'):
        detail = str(y.get('detail') or '')
        if detail.startswith('tls_untrusted'):
            return ('YouTube: no CA list on this machine trusts the certificate this network presents (see tls.hosts '
                    'for who signed it); yt-dlp cannot read YouTube')
        if y.get('blocked'):
            return 'YouTube refuses this IP (bot check / HTTP 429); yt-dlp cannot read YouTube from here right now'
        return f'YouTube metadata failed: {detail[:200]}'
    if not y.get('section'):
        return f"YouTube metadata works but the section download failed: {str(y.get('section_detail') or '')[:200]}"
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['preflight', 'full'])
    args = ap.parse_args()
    cfg = C.config()
    checks, problems = preflight(cfg)
    report = {'ok': not problems, 'checks': checks, 'problems': problems}
    if args.mode == 'full' and checks.get('searxng'):
        notes, lanes = [], {'image': True, 'video': True}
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
                measured['search'] = max(measured.get('search', 0), q['seconds'])
                if not q['results']:
                    lanes[lane] = False
                    problems.append(f'{lane} query returned nothing')
                if q['not_asked_but_answered']:
                    problems.append(f"{lane} search: SearXNG also asked engines that were not named "
                                    f"({', '.join(q['not_asked_but_answered'][:6])}); engine groups do not hold")
                if q['engines_without_results']:
                    notes.append(f"{lane} engines without results here: {', '.join(q['engines_without_results'])}")
            except Exception as e:  # noqa: BLE001
                lanes[lane] = False
                problems.append(f'{lane} query failed: {type(e).__name__}: {e}'[:160])
        try:
            report['tls'] = tls_report(cfg)
        except Exception as e:  # noqa: BLE001
            notes.append(f'TLS report failed: {type(e).__name__}: {e}'[:160])
        if checks.get('yt_dlp') and checks.get('ffmpeg'):
            try:
                report['youtube'], timing = youtube_probe(cfg)
                report['youtube_timing_s'] = timing
                if report['youtube'].get('metadata'):
                    measured['video_meta'] = timing['video_meta'] + float(cfg['ytdlp']['pace_s'])
                if report['youtube'].get('section'):
                    measured['video_clip'] = timing['section_5s'] * 2
                why = youtube_problem(report['youtube'])
                if why:
                    lanes['video'] = False
                    problems.append(why)
            except Exception as e:  # noqa: BLE001
                lanes['video'] = False
                problems.append(f'YouTube probe failed: {type(e).__name__}: {e}'[:160])
        else:
            lanes['video'] = False
        if measured:
            C.write_json(C.state_dir() / 'measured.json', {'step_cost_s': measured, 'measured_at': time.time()})
            report['measured_step_cost_s'] = measured
        report.update(ok=not problems, lanes=lanes, notes=notes)
    C.emit(report, 0 if report['ok'] else 1)


if __name__ == '__main__':
    main()
