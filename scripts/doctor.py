#!/usr/bin/env python3
"""doctor.py: is this machine ready, and how long do the steps really take here?

  doctor.py preflight   fast, run before every shot: tools, Python modules, SearXNG (started when it is down), disk
  doctor.py full        preflight + engine registry against config/engines.yml + one image query + one video query
                        + a YouTube probe (metadata, storyboard sheet, 5 s section). Writes <state>/measured.json.

Exit code 0 when everything needed for a shot works, 1 otherwise. `full` tells which layer YouTube blocks, if any.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from smflib import common as C          # noqa: E402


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


def live_query(cfg, lane):
    from smflib import searx
    sx = cfg['searxng']
    engines = (cfg['video']['rounds'][0]['engines'] if lane == 'video' else cfg['image']['groups']['web']['engines'])
    q = cfg['doctor']['test_video_query' if lane == 'video' else 'test_image_query']
    t0 = time.monotonic()
    resp = searx.query(sx['url'], q, 'videos' if lane == 'video' else 'images', engines, 40)
    dur = round(time.monotonic() - t0, 1)
    per = {}
    for r in resp.get('results') or []:
        if lane == 'video' or r.get('img_src'):
            per[r.get('engine')] = per.get(r.get('engine'), 0) + 1
    silent = [e for e in engines if e not in per]
    return {'query': q, 'seconds': dur, 'results': len(resp.get('results') or []), 'per_engine': per,
            'engines_without_results': silent, 'unresponsive_engines': resp.get('unresponsive_engines') or []}


def youtube_probe(cfg):
    from smflib import ff, storyboard as SB, ytdlp as Y
    url = cfg['doctor']['test_video_url']
    out, timing = {'url': url}, {}
    tmp = C.cache_dir('doctor')
    for p in tmp.glob('*'):
        p.unlink(missing_ok=True)
    t0 = time.monotonic()
    r, blocked = Y.call(url, ['-J', '--skip-download'], 60, cfg)
    timing['video_meta'] = round(time.monotonic() - t0, 1)
    if r['rc'] != 0 or r['timed_out']:
        out.update(metadata=False, blocked=blocked, detail=C.tail(r['err'], 240))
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
    out.update(section=bool(path), section_blocked=blocked or None, section_detail=None if path else C.scrub(err or '')[:200])
    if path:
        out['section_probe'] = ff.probe(path)
    return out, timing


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['preflight', 'full'])
    args = ap.parse_args()
    cfg = C.config()
    checks, problems = preflight(cfg)
    report = {'ok': not problems, 'checks': checks, 'problems': problems}
    if args.mode == 'full' and checks.get('searxng'):
        notes = []
        try:
            report['registry'] = registry(cfg)
            if not report['registry']['pass']:
                notes.append('engine on/off state differs from config/engines.yml: run install/apply_engines.py')
        except Exception as e:  # noqa: BLE001
            notes.append(f'registry check failed: {type(e).__name__}')
        measured = {}
        for lane in ('image', 'video'):
            try:
                report[f'{lane}_query'] = live_query(cfg, lane)
                measured['search'] = max(measured.get('search', 0), report[f'{lane}_query']['seconds'])
                if not report[f'{lane}_query']['results']:
                    notes.append(f'{lane} query returned nothing')
            except Exception as e:  # noqa: BLE001
                notes.append(f'{lane} query failed: {type(e).__name__}: {e}'[:160])
        if checks.get('yt_dlp') and checks.get('ffmpeg'):
            try:
                report['youtube'], timing = youtube_probe(cfg)
                report['youtube_timing_s'] = timing
                if report['youtube'].get('metadata'):
                    measured['video_meta'] = timing['video_meta'] + float(cfg['ytdlp']['pace_s'])
                if report['youtube'].get('section'):
                    measured['video_clip'] = timing['section_5s'] * 2
                if not report['youtube'].get('metadata'):
                    notes.append('YouTube metadata failed' + (' (bot check / 429: this IP is blocked)' if report['youtube'].get('blocked') else ''))
                elif not report['youtube'].get('section'):
                    notes.append('YouTube metadata works but the section download failed')
            except Exception as e:  # noqa: BLE001
                notes.append(f'YouTube probe failed: {type(e).__name__}: {e}'[:160])
        if measured:
            C.write_json(C.state_dir() / 'measured.json', {'step_cost_s': measured, 'measured_at': time.time()})
            report['measured_step_cost_s'] = measured
        report['notes'] = notes
    C.emit(report, 0 if report['ok'] else 1)


if __name__ == '__main__':
    main()
