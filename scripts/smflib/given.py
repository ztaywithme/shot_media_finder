"""A request that brings its own candidates.

Such a request names the videos to look at for one shot, in an order, often with the stretches to look at first, the
rules a take must pass (H1, H2, …), the preferences it is scored on (S1, S2, …) and the bar at which to stop:

    HARD REQUIREMENTS (fail any = reject the segment):
    H1. An analog cassette deck is in frame …
    SOFT PREFERENCES (score 0–2 each, max 12):
    S1. Warm lamp light …
    - STOP as soon as a candidate passes H1–H6 AND scores ≥ 8/12 with S1 ≥ 1.
    CANDIDATES:
    1. https://www.youtube.com/watch?v=… — what it is — range: 02:00–02:20 first, then 00:10–00:25; skip 05:00–05:30
    2. https://… — … — range: full (10:00)
    RESERVE (only if 1–2 all fail): https://… — … — ranges: 0:30–0:45, 1:10–1:20

parse() reads that. A shot opened with it (shot.py begin --given FILE) searches nothing: its candidates are the videos
of the request, read in the request's order. Only the list of links is needed; a request without rules is judged like
any other shot.

What the request says about a video (its title, what is said in it, where to look) was written without a look at its
frames. It says where to look first, nothing more.
"""
from __future__ import annotations

import pathlib
import re

from . import searx
from . import shotstate as SS
from . import wikimedia

URL = re.compile(r'https?://[^\s<>"\'|\]]+')
TIME = r'\d{1,3}(?::\d{2}){1,2}'
SPAN = re.compile(rf'({TIME})\s*(?:[–—-]|to)\s*({TIME})')
RULE = re.compile(r'^\s*(?:[-*•]\s*)?([HS])\s?(\d{1,2})\s*[.):]\s+(\S.*)$')
NUMBERED = re.compile(r'^\s*(?:[-*•]\s*)?(R?\d{1,3})\s*[.)]\s', re.I)
HEAD_CANDIDATES = re.compile(r'^[\s#*>-]*CANDIDATES?\b', re.I)
HEAD_RESERVE = re.compile(r'^[\s#*>-]*RESERVES?\b', re.I)
LEAVE_OUT = re.compile(r'\b(skip|avoid|except|exclud\w*|leave out)\b', re.I)
AT_LEAST = r'(?:≥|>=|=>|at least)'
BAR = re.compile(rf'{AT_LEAST}\s*(\d{{1,3}})\s*/\s*(\d{{1,3}})')
BAR_BARE = re.compile(r'\b(\d{1,3})\s*/\s*(\d{1,3})\b')
NEEDS = re.compile(rf'\b(S\d{{1,2}})\s*{AT_LEAST}\s*(\d)')
NOT_VIOLATED = re.compile(r'\b(S\d{1,2})\s+(?:is\s+)?not\s+violated', re.I)
NUMBER_WORDS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6}
TRUTH = ('evidence', 'representative', 'illustrative', 'symbolic')
YES, NO = {'y', 'yes', 'pass', 'passed', 'true', 'ok', '1'}, {'n', 'no', 'fail', 'failed', 'false', '0'}
ENGINE = 'given'


def seconds(text):
    """'1:45' or '1:02:03' → seconds ('00:60' is 60)."""
    sec = 0.0
    for part in str(text).split(':'):
        sec = sec * 60 + float(part)
    return sec


def clock(t, tenths=False):
    """Seconds → 'm:ss' (or 'm:ss.s')."""
    t = max(0.0, float(t))
    m, s = int(t // 60), t - 60 * int(t // 60)
    return f'{m}:{s:04.1f}' if tenths else f'{m}:{int(s):02d}'


def spans_of(text):
    out = []
    for a, b in SPAN.findall(text):
        a, b = seconds(a), seconds(b)
        if b > a and [a, b] not in out:
            out.append([a, b])
    return out


def ranges(note):
    """What a candidate's line says about where to look → (look, avoid, whole).
    look: stretches to look at, in the order they are named; avoid: stretches to leave out; whole: the line asks for
    the whole video, or names no stretch at all."""
    m = re.search(r'\branges?\s*:\s*', note, re.I)
    text = note[m.end():] if m else note
    look, avoid = [], []
    for piece in text.split(';'):
        before, _word, after = (LEAVE_OUT.split(piece, maxsplit=1) + ['', ''])[:3]
        look += [s for s in spans_of(before) if s not in look]
        avoid += [s for s in spans_of(after) if s not in avoid]
    whole = bool(re.search(r'\b(full|whole|entire)\b', LEAVE_OUT.split(text, maxsplit=1)[0], re.I)) or not look
    return look, avoid, whole


def candidates(lines):
    """The lines that name a video, in their order, the reserve last. The list starts at the last line that begins
    with CANDIDATES (a file may show the same links in a table before the request); without such a line every line
    with a link counts."""
    linked = [n for n, ln in enumerate(lines) if URL.search(ln)]
    # the last such line that has a link after it ("Candidates that fail …" further down is no heading of a list)
    heads = [n for n, ln in enumerate(lines) if HEAD_CANDIDATES.match(ln) and not URL.search(ln)
             and any(k > n for k in linked)]
    out, reserve = [], False
    for ln in lines[(heads[-1] + 1) if heads else 0:]:
        if HEAD_RESERVE.match(ln):
            reserve = True
        m = URL.search(ln)
        if not m:
            continue
        url = m.group(0).rstrip('.,;:)')
        note = ln[m.end():].strip().lstrip('—–-:|').strip()[:500]
        label = NUMBERED.match(ln)
        look, avoid, whole = ranges(note)
        title = re.split(r'\s*[—–-]\s*ranges?\s*:', note, maxsplit=1, flags=re.I)[0].strip(' —–-')
        out.append({'no': label.group(1).upper() if label else None, 'reserve': reserve, 'url': url,
                    'title': title[:200], 'note': note, 'look': look, 'avoid': avoid, 'whole': whole})
    out = [c for c in out if not c['reserve']] + [c for c in out if c['reserve']]
    main = spare = 0
    for c in out:                                    # every candidate has a number: 1, 2, … and R1, R2, … for the reserve
        if c['reserve']:
            spare += 1
            c['no'] = c['no'] if str(c['no'] or '').startswith('R') else f'R{spare}'
        else:
            main += 1
            c['no'] = c['no'] or str(main)
    return out


def rules(lines):
    """→ (hard rules, soft rules): [{'id', 'text'}] and [{'id', 'text', 'max'}]. A soft rule is scored from 0 to the
    number the request names ("score 0–2 each"), 2 when it names none."""
    text = '\n'.join(lines)
    scale = re.search(r'\b0\s*(?:[–—-]|to)\s*(\d)\s*(?:each|per|points?|for)', text, re.I)
    top = int(scale.group(1)) if scale else 2
    hard, soft = [], []
    for ln in lines:
        m = RULE.match(ln)
        if not m:
            continue
        kind, rid, said = m.group(1), m.group(1) + str(int(m.group(2))), m.group(3).strip()[:400]
        rows = hard if kind == 'H' else soft
        if rid not in [r['id'] for r in rows]:
            rows.append({'id': rid, 'text': said} if kind == 'H' else {'id': rid, 'text': said, 'max': top})
    return hard, soft


def stop_rule(lines, soft):
    """The request's own stop: "STOP as soon as a candidate passes H1–H6 AND scores ≥ 8/12 with S1 ≥ 1".
    → {'bar', 'of', 'needs': {'S1': 1}, 'line'} or None when it names none."""
    if not soft:
        return None
    ids = {r['id'] for r in soft}
    plain = [ln for ln in lines if not URL.search(ln)]        # a candidate's line says "stop before 0:20" of a video
    stops = [ln for ln in plain if re.search(r'\bstop\b', ln, re.I) and '/' in ln]
    for ln, pattern in [(ln, BAR) for ln in stops] + [(ln, BAR_BARE) for ln in stops] + [(ln, BAR) for ln in plain]:
        m = pattern.search(ln)
        if not m or int(m.group(1)) > int(m.group(2)):
            continue
        needs = {k: int(v) for k, v in NEEDS.findall(ln) if k in ids}
        needs.update({k.upper(): 1 for k in NOT_VIOLATED.findall(ln) if k.upper() in ids and k.upper() not in needs})
        return {'bar': int(m.group(1)), 'of': int(m.group(2)), 'needs': needs,
                'line': ln.strip().lstrip('-*• ').strip()[:300]}
    return None


def said(text, pattern):
    m = re.search(pattern, text, re.I | re.M)
    return m.group(1).strip().strip('"“”').strip() if m else None


def parse(text):
    """A request → {'shot_id', 'candidates', 'hard', 'soft', 'stop', 'want', 'shot'}.
    `shot` holds what the request itself says about the shot (line, idea, seconds): the shot when no plan has it."""
    text = str(text or '').replace('\r\n', '\n').replace('\r', '\n').replace('﻿', '')
    lines = [ln for ln in text.split('\n') if not re.match(r'^\s*(```|~~~)', ln)]
    hard, soft = rules(lines)
    # the id as the request's own output format names it, else the word after "shot" that looks like one (it holds a
    # digit and an underscore or a hyphen: "shot b7_u1_s2", not "shot two-door")
    sid = said(text, r'"shot_id"\s*:\s*"([^"]+)"') \
        or said(text, r'\bshot\s+((?=[A-Za-z0-9_-]*\d)[A-Za-z0-9]+(?:[_-][A-Za-z0-9]+)+)\b')
    n = said(text, r'\bat most\s+(one|two|three|four|five|six|\d+)\s+media') \
        or said(text, r'\bselecting\s+(one|two|three|four|five|six|\d+)\b')
    want = NUMBER_WORDS.get(str(n or '').lower()) or (int(n) if str(n or '').isdigit() else 1)
    dur = said(text, r'\bshot runs\s+(\d+(?:\.\d+)?)\s*s') or said(text, r'\babout\s+(\d+(?:\.\d+)?)\s*(?:s\b|sec)')
    truth = (said(text, r'\btruth class\s*:\s*([a-z]+)') or '').lower()
    shot = {'shot_id': sid, 'narration': said(text, r'^\s*NARRATION\s*:\s*(.+)$'),
            'shot_idea': said(text, r'^\s*SHOT IDEA\s*:\s*(.+)$'), 'dur': float(dur) if dur else None,
            'truth_class': truth if truth in TRUTH else 'representative', 'allowed_sources': ['youtube_real'],
            'tier': 'standard'}
    return {'shot_id': sid, 'candidates': candidates(lines), 'hard': hard, 'soft': soft,
            'stop': stop_rule(lines, soft), 'want': max(1, want),
            'shot': {k: v for k, v in shot.items() if v is not None} if sid else None}


def read(path):
    """parse() of a file; `file` is its name without the folder."""
    p = pathlib.Path(path)
    out = parse(p.read_text(encoding='utf-8', errors='replace'))
    out['file'] = p.name
    return out


def admit(req, cfg, exclude=None):
    """The request's candidates as candidates of a shot → (rows for Shot.new_cand, [{'no', 'url', 'why'}] not taken).
    A link is not taken when its host is none the video steps can read, when it is an upright short, a video that
    stands twice in the list, or one that is excluded for this shot."""
    v = cfg['video']
    most = int(((cfg.get('time') or {}).get('given') or {}).get('max_candidates') or 40)
    kept, left, seen = [], [], set()
    for c in req['candidates']:
        key, host = searx.video_key(c['url'])
        url = f'https://www.youtube.com/watch?v={key[3:]}' if key.startswith('yt:') else c['url']
        why = ('vertical_short' if '/shorts/' in c['url']
               else 'host_not_allowed' if not searx.host_in(host, v['allowed_hosts'])
               else 'blocklist_domain' if searx.host_in(host, cfg['blocklist'].get('domains') or [])
               else 'wikimedia_no_contact' if wikimedia.ours(url, cfg) and not wikimedia.agent(cfg)
               else 'named_twice' if key in seen
               else 'excluded_media' if searx.excluded(key, url, exclude)
               else 'more_than_the_shot_takes' if len(kept) >= most else None)
        if why:
            left.append({'no': c['no'], 'url': c['url'], 'why': why})
            continue
        seen.add(key)
        kept.append({'key': key, 'url': url, 'page_url': c['url'], 'title': c['title'] or c['url'], 'author': '',
                     'host': host, 'engine': ENGINE, 'engines': [ENGINE], 'round': 0,
                     'given': {k: c[k] for k in ('no', 'reserve', 'note', 'look', 'avoid', 'whole')}})
    return kept, left


def limit_for(tier, n, cfg, asked=None):
    """The time limit of a shot that looks at n given candidates: time.given.per_candidate_s for each, at least the
    tier's own video limit, at most time.given.limit_max_s. A limit that was asked for is kept as asked."""
    if asked:
        return float(asked)
    g = (cfg['time'].get('given') or {})
    base = SS.limits_for(tier, [SS.VIDEO], cfg)[0]
    return min(max(base, float(g.get('per_candidate_s') or 90) * n), max(base, float(g.get('limit_max_s') or 1800)))


def state(req, rows, left):
    """What the shot keeps of the request (its `given`)."""
    stop = req.get('stop') or {}
    return {'file': req.get('file'), 'count': len(rows), 'not_taken': left,
            'hard': req['hard'], 'soft': req['soft'], 'soft_max': sum(int(r['max']) for r in req['soft']),
            'bar': stop.get('bar'), 'bar_of': stop.get('of'), 'needs': stop.get('needs') or {},
            'stop_line': stop.get('line')}


def stop_words(g):
    """The stop rule as the scripts read it, in one line."""
    if g.get('bar') is None:
        return None
    needs = ''.join(f' and {k} ≥ {n}' for k, n in sorted((g.get('needs') or {}).items()))
    return f"a take that is accepted, with S ≥ {g['bar']} of {g['soft_max']}{needs}"


def rules_form(g):
    """How the judge answers the rules: '--rules H1=y,H2=y,S1=2,S2=0'."""
    return '--rules ' + ','.join([f"{r['id']}=y|n" for r in g.get('hard') or []]
                                 + [f"{r['id']}=0..{r['max']}" for r in g.get('soft') or []])


def brief(g):
    """The request's part of the shot's brief."""
    soft = g.get('soft') or []
    out = {'candidates': g.get('count'),
           'search': 'none: this shot looks only at the candidates of the request, in its order, the reserve last',
           'hard_rules': {r['id']: r['text'] for r in g.get('hard') or []},
           'soft_rules': {r['id']: r['text'] for r in soft},
           'soft_scale': f"0 to {soft[0]['max']} each, {g.get('soft_max')} at most" if soft else None,
           'stop_said': g.get('stop_line'), 'stop_when': stop_words(g),
           'judge_with': rules_form(g) if g.get('hard') or soft else None}
    return {k: v for k, v in out.items() if v not in (None, {}, [], '')}


def answers(text):
    """'H1=y, H2=n S1=2' → {'H1': 'y', 'H2': 'n', 'S1': '2'} (keys in capitals, values as written, lower case)."""
    out = {}
    for item in re.split(r'[,;\s]+', str(text or '').strip()):
        if item:
            k, sep, val = item.replace(':', '=').partition('=')
            out[k.strip().upper()] = val.strip().lower() if sep else ''
    return out


def check(g, text, need_all=True):
    """The judge's answers to the request's rules → (rules, None) or (None, refusal).
    rules = {'hard': {'H1': True}, 'soft': {'S1': 2}, 'failed': ['H2'], 'soft_total', 'soft_max', 'bar'}.
    With need_all every H and every S must be answered: a take is not scored on part of the rules."""
    hard, soft = g.get('hard') or [], g.get('soft') or []
    got = answers(text)
    known = [r['id'] for r in hard + soft]
    form = rules_form(g)
    unknown = sorted(k for k in got if k not in known)
    if unknown:
        return None, {'error': 'unknown_rule', 'unknown': unknown, 'rules': known,
                      'hint': f'This shot has the rules {", ".join(known) or "(none)"}. Answer them as: {form}'}
    out = {'hard': {}, 'soft': {}}
    bad = []
    for r in hard:
        val = got.get(r['id'])
        if val in YES or val in NO:
            out['hard'][r['id']] = val in YES
        elif val is not None:
            bad.append(f"{r['id']}={val} (y or n)")
    for r in soft:
        val = got.get(r['id'])
        if val is not None and val.isdigit() and int(val) <= int(r['max']):
            out['soft'][r['id']] = int(val)
        elif val is not None:
            bad.append(f"{r['id']}={val} (0 to {r['max']})")
    if bad:
        return None, {'error': 'bad_rule_answer', 'bad': bad, 'hint': f'Answer the rules as: {form}'}
    missing = [k for k in known if k not in out['hard'] and k not in out['soft']]
    if need_all and missing:
        return None, {'error': 'rules_unanswered', 'missing': missing,
                      'hint': 'A take of this shot is judged on every rule of the request, each answered from the '
                              f'frames: {form}. An H rule the frames do not show to be met is n.'}
    out.update(failed=[k for k, ok in out['hard'].items() if not ok], soft_total=sum(out['soft'].values()),
               soft_max=g.get('soft_max') or 0, bar=g.get('bar'))
    return out, None


def reaches(g, rules, accepted):
    """Does an accepted take reach the request's stop bar? None when the request names no bar."""
    if g.get('bar') is None:
        return None
    return bool(accepted and not rules.get('failed') and rules.get('soft_total', 0) >= int(g['bar'])
                and all(rules['soft'].get(k, 0) >= int(n) for k, n in (g.get('needs') or {}).items()))


def card(c):
    """What the request says about one candidate, for the answers of the steps."""
    g = c.get('given') or {}
    dur = float(c.get('duration_s') or 0)
    look = g.get('look') or []
    out = {'no': g.get('no'), 'reserve': g.get('reserve') or None, 'said': g.get('note'),
           'look_first': [f'{clock(a)}-{clock(b)}' for a, b in look] or ('the whole video' if g.get('whole') else None),
           'then_whole_video': bool(look and g.get('whole')) or None,
           'leave_out': [f'{clock(a)}-{clock(b)}' for a, b in g.get('avoid') or []] or None,
           # a stretch that begins after the video ends: the link or the time is not what the request meant
           'outside_this_video': [f'{clock(a)}-{clock(b)}' for a, b in look if dur and a >= dur - 1] or None}
    return {k: v for k, v in out.items() if v is not None}


def first_look(c, cfg):
    """The command that looks at a candidate where the request says to look first. Stretches that fit a fine window
    go straight to the frames of every second; longer ones, and a video named in full, are laid out coarsely first."""
    g, v, cid = c.get('given') or {}, cfg['video'], c['cand_id']
    dur = float(c.get('duration_s') or 0)
    spans = [[a, min(b, dur) if dur else b] for a, b in g.get('look') or [] if not dur or a < dur - 1]
    spans = [s for s in spans if s[1] - s[0] >= 1][:int(v['max_windows'])]
    whole = f'video_coarse.py --cand {cid}'
    if not spans:
        return whole + ('  (the stretch the request names lies outside this video: look at the whole of it)'
                        if g.get('look') else '  (the request names the whole video)')
    if all(b - a <= float(v['window_max_s']) for a, b in spans):
        return (f'video_fine.py --cand {cid}' + ''.join(f' --window {a:g}-{b:g}' for a, b in spans)
                + f'  (the stretches the request names, a frame each second). Nothing there that serves: {whole} for '
                  'the whole video')
    return (f'video_coarse.py --cand {cid} --spans ' + ','.join(f'{a:g}-{b:g}' for a, b in spans)
            + f'  (the stretches the request names). Nothing there that serves: {whole} for the whole video')


def unread(s):
    """The request's candidates nobody has read yet, in the request's order."""
    order = s.d['lanes'][SS.VIDEO].get('order') or []
    return [cid for cid in order if s.d['cands'][cid].get('state') == 'new']


def go_on(s):
    """What comes after a candidate of a request that did not end the shot."""
    left = unread(s)
    if left:
        return (f'video_meta.py --cand {left[0]}  (the next candidate of the request; {len(left)} are not looked at '
                'yet)')
    return ('Every candidate of the request was looked at: shot.py finish (it returns the best take that was '
            'accepted, or that none was). Nothing is searched for this shot.')


def looked_at(c):
    """Which parts of a video were laid out as frames, in words."""
    out = []
    co = c.get('coarse') or {}
    if co:
        spans = co.get('spans') or []
        out.append((', '.join(f'{clock(a)}-{clock(b)}' for a, b in spans) if spans else 'the whole video')
                   + ' (coarse sheet)')
    out += [f"{clock(f['t0'])}-{clock(f['t1'])} (a frame each second)" for f in c.get('fine') or []]
    return '; '.join(out) or None


def row(c):
    """One candidate of the request as the result shows it."""
    v, g = c.get('verdict') or {}, c.get('given') or {}
    r = v.get('rules') or c.get('rules') or {}
    seen = looked_at(c)
    state_ = c.get('state')
    verdict = ('pass' if state_ == 'ready' else 'pass, no clip' if state_ == 'accepted'
               else 'fail' if state_ in ('rejected', 'blocked', 'source_blocked')
               else 'not_judged' if seen else 'not_looked_at')
    out = {'no': g.get('no'), 'cand_id': c['cand_id'], 'url': c.get('url'), 'range_read': seen, 'verdict': verdict,
           'reason': v.get('reject_reason') or c.get('reject_reason'),
           'hard': r.get('hard') or None, 'soft': r.get('soft') or None,
           'score': r.get('soft_total') if r.get('soft') else None,
           'what_is_visible': str(v.get('observation') or c.get('observation') or '')[:300] or None}
    return {k: val for k, val in out.items() if val is not None}


def report(s, pick, stopped):
    """The request's part of the result: what the request asked back (the chosen take with its rules and points, and
    every candidate with what was read of it and how it fared), next to why the shot stopped."""
    g = s.d['given']
    order = s.d['lanes'][SS.VIDEO].get('order') or []
    rows = [row(s.d['cands'][cid]) for cid in order if cid in s.d['cands']]
    chosen = None
    if pick is not None:
        v = pick.get('verdict') or {}
        r = v.get('rules') or {}
        a, b = v.get('in_s'), v.get('out_s')
        chosen = {'no': (pick.get('given') or {}).get('no'), 'url': pick.get('url'),
                  'in': clock(a, True) if a is not None else None, 'out': clock(b, True) if b is not None else None,
                  'duration_s': v.get('usable_s'), 'hard': r.get('hard') or None, 'soft': r.get('soft') or None,
                  'score': r.get('soft_total') if r.get('soft') else None, 'score_of': g.get('soft_max') or None,
                  'reaches_bar': r.get('reaches_bar'), 'what_is_visible': v.get('observation')}
        chosen = {k: val for k, val in chosen.items() if val is not None}
    out = {'from': g.get('file'), 'candidates': g.get('count'), 'stopped': stopped,
           'bar': f"{g['bar']}/{g.get('bar_of') or g.get('soft_max')}" if g.get('bar') is not None else None,
           'chosen': chosen, 'reviewed': rows,
           'not_looked_at': len([r for r in rows if r['verdict'] == 'not_looked_at']) or None,
           'not_taken': g.get('not_taken') or None}
    return {k: val for k, val in out.items() if val is not None}
