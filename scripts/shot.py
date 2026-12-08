#!/usr/bin/env python3
"""shot.py: open a shot, keep its clock, record the judge's verdicts, write the result.

  shot.py begin  --shot FILE|-            one shot (plan fields), or {"shot":…, "unit_context":…, "exclude_media":[…], "time_limit_s":N}
  shot.py begin  --plan PLAN --shot-id ID take the shot and its unit context from a whole plan
  shot.py begin  [--plan PLAN] --given FILE   a request that brings its own candidates: nothing is searched (smflib/given.py)
  shot.py plan   --plan PLAN              list the shots of a plan (hero first) with their state
  shot.py status                          clock, lanes, candidates
  shot.py shortlist --lane image --keep i03,i07 [--reject i01:WRONG_SUBJECT,…]
  shot.py judge  --cand v01 --stage coarse --windows 120-140,300-318 | --reject CODE
  shot.py judge  --cand v01 --stage final --in 124 --out 131.5 --nf .8 --fi .8 --eq .7 --tf .8 --usable-as representative …
  shot.py judge  --cand i03 --stage full  --nf .8 --fi .9 --eq .7 --tf .8 --usable-as evidence --crop169 yes …
  shot.py finish                          pick, copy the media, write result.json
"""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import re
import shutil
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from smflib import common as C          # noqa: E402
from smflib import given                # noqa: E402
from smflib import scoring              # noqa: E402
from smflib import searx                # noqa: E402
from smflib import shotstate as SS      # noqa: E402
from smflib import stills               # noqa: E402

VIDEO_PENDING = ('meta', 'coarse', 'windowed', 'fine', 'accepted')
IMAGE_PENDING = ('shortlisted', 'full')


# ------------------------------------------------------------------ input
def unit_context(unit):
    intent = unit.get('intent') or {}
    ctx = {'must_avoid': intent.get('must_avoid') or [], 'must_preserve': intent.get('must_preserve') or [],
           'visual_idea': unit.get('visual_idea'), 'forbidden_literals': unit.get('forbidden_literals') or []}
    return {k: v for k, v in ctx.items() if v}


def plan_shots(plan):
    for beat in plan.get('beats') or []:
        for unit in beat.get('units') or []:
            for shot in unit.get('shots') or []:
                yield shot, unit


def read_input(args, req=None):
    """-> (shot, unit context, excluded media, time limit, number of the shot in its plan or None, scope or None).
    A shot of a plan is named by its id or by its number: the shots of a plan count from 1 in the order they stand
    in the file (beat after beat, unit after unit). `scope` names the shots of the plan and those of the shot's unit,
    and holds the plan's shots by their id: {'plan': [ids], 'unit': [ids], 'shots': {id: shot}}.
    `req`: a request that brings its own candidates (given.read). It names the shot when nothing else does, and when
    neither a plan nor a shot file is given, what it says about the shot (line, idea, seconds) is the shot."""
    if req and not args.shot_id and not args.shot_no:
        args.shot_id = req.get('shot_id')
    if args.plan:
        with open(args.plan, encoding='utf-8') as f:
            plan = json.load(f)
        shots = list(plan_shots(plan))
        for no, (shot, unit) in enumerate(shots, 1):
            if (shot.get('shot_id') == args.shot_id) if args.shot_id else (no == args.shot_no):
                scope = {'plan': [x.get('shot_id') for x, _u in shots if x.get('shot_id')],
                         'unit': [x.get('shot_id') for x in unit.get('shots') or [] if x.get('shot_id')],
                         'shots': {x['shot_id']: x for x, _u in shots if x.get('shot_id')}}
                return shot, unit_context(unit), [], None, no, scope
        C.emit({'ok': False, 'error': 'shot_not_in_plan', 'shot_id': args.shot_id, 'shot_no': args.shot_no,
                'shots_in_plan': len(shots),
                'hint': f'Give --shot-id ID or --shot-no N. This plan has the shots 1 to {len(shots)}.'}, SS.EXIT_ERROR)
    if not args.shot and req and req.get('shot'):
        return req['shot'], {}, [], None, None, None
    if not args.shot:
        C.emit({'ok': False, 'error': 'no_input',
                'hint': 'Give --shot FILE (or -), or --plan PLAN with --shot-id ID or --shot-no N.'
                        + (' The request names no shot id: add --shot-id ID.' if req else '')}, SS.EXIT_ERROR)
    raw = sys.stdin.read() if args.shot == '-' else pathlib.Path(args.shot).read_text(encoding='utf-8')
    j = json.loads(raw)
    if isinstance(j.get('shot'), dict):
        args.min_media = args.min_media or j.get('min_media')
        return j['shot'], j.get('unit_context') or {}, j.get('exclude_media') or [], j.get('time_limit_s'), None, None
    return j, {}, [], None, None, None


def used_by_other_shots(scope, own):
    """What the other shots of the plan have already chosen on this machine, read from their results in the state
    folder, so that one stretch of film or one picture does not serve two shots. (Two shots of one unit, ten seconds
    apart in the film, got clips of the same video that shared 1.2 s.)
    A result that was made for another shot of the same id (SS.changed: the plan was written anew) is not a choice
    of this plan and is left out.
    → [{'shot_id', 'same_unit', 'kind', 'title', 'url', and 'key', 'in_s', 'out_s' (video) or 'dhash' (picture)}]"""
    out = []
    for sid in scope['plan']:
        path = C.state_dir() / 'shots' / C.safe_name(sid) / 'result.json'
        if sid == own or not path.exists():
            continue
        state = C.read_json(path.with_name('state.json'))
        if state and SS.changed(state, (scope.get('shots') or {}).get(sid) or state.get('shot') or {}):
            continue
        for m in answer(None, C.read_json(path)).get('media') or []:
            key = str(m.get('key') or '')
            row = {'shot_id': sid, 'same_unit': sid in scope['unit'], 'kind': m.get('kind'),
                   'title': (m.get('title') or '')[:70], 'url': m.get('source_url')}
            if m.get('kind') == SS.VIDEO and '@' in key and m.get('in_s') is not None and m.get('out_s') is not None:
                row.update(key=key.rsplit('@', 1)[0], in_s=m['in_s'], out_s=m['out_s'])
            elif m.get('kind') == SS.IMAGE:
                try:
                    row['dhash'] = int(key[4:], 16) or None if key.startswith('img:') else None
                except ValueError:
                    row['dhash'] = None
            else:
                continue
            out.append(row)
    return out


def answer(no, result):
    """The short answer for whoever asked for the shot: the media that were chosen, best first, at most as many as
    were wanted, and why the shot stopped. `media` is always a list; it is empty when nothing was found."""
    result = result or {}
    wanted = max(1, int(result.get('wanted') or 1))
    media = []
    if result.get('status') in ('video', 'image') and result.get('media'):
        media = ([result['media']] + list(result.get('alternates') or []))[:wanted]
    found = bool(media)
    out = {'shot_no': no, 'shot_id': result.get('shot_id'), 'found': found, 'status': result.get('status'),
           'wanted': wanted, 'count': len(media), 'complete': len(media) >= wanted,
           'stopped_by': result.get('stopped_by') or ('enough' if found else result.get('reason')),
           'reason': None if found else result.get('reason'), 'youtube': result.get('youtube'), 'media': media,
           # a shot opened with a request that brought its own candidates: the chosen take with the request's rules
           # and points, and every candidate with what was read of it and how it fared
           'given': result.get('given')}
    return {k: v for k, v in out.items() if v is not None}


YOUTUBE_COUNTS = ('calls', 'without_login', 'with_login', 'through_proxy', 'not_answered', 'bot_checks')


def youtube_calls(d):
    """How the shot's YouTube calls were answered, added up over its steps (ytdlp.tally); None when it made none."""
    got = d.get('youtube') or {}
    return {k: int(got.get(k) or 0) for k in YOUTUBE_COUNTS} if got.get('calls') else None


def shot_limits(shot, lanes, cfg, want, given=None):
    """(the shot's time limit, the video lane's share of it) in seconds. A limit that was given is kept as given."""
    tier = 'hero' if shot.get('tier') == 'hero' else 'standard'
    limit, cap = SS.limits_for(tier, lanes, cfg, given)
    if not given and want > 1:
        # every media wanted beyond the first adds a share of the limit; the video lane's share grows with it
        limit, cap = SS.limits_for(tier, lanes, cfg, limit * (1 + float(cfg['time'].get('extra_per_media') or 0) * (want - 1)))
    if not given and SS.IMAGE in lanes and stills.is_document(shot):
        # a document page is found by rewriting the query, round after round; each round also asks the scanned
        # pages of archive.org, which takes longer than the picture engines
        limit += float(cfg['time'].get('document_extra_s') or 0)
    return limit, cap


def wanted_media(args, cfg):
    """How many media the shot should return: --min-media (or the envelope's min_media), else result.min_media."""
    rc = cfg.get('result') or {}
    try:
        n = int(args.min_media or rc.get('min_media') or 1)
    except (TypeError, ValueError):
        n = 1
    return max(1, min(int(rc.get('max_media') or 6), n))


def era_level(s):
    """How strict the plan is about the period, from the shot's evidence contract: `required` when the date the
    picture was made or the period it may show is required, else `preferred` or `context`. None without a contract."""
    ev = s.get('evidence_contract') or {}
    levels = {str(v.get('level') or '').lower() for k, v in ev.items()
              if k in ('capture_date', 'visible_period_compatibility') and isinstance(v, dict)}
    return next((x for x in ('required', 'preferred', 'context') if x in levels), None)


def brief(d):
    """What the judge must keep in mind for this shot, without the plan's bookkeeping fields."""
    s, ctx = d['shot'], d.get('unit_context') or {}
    subj, idn = s.get('subject') or {}, s.get('identity') or {}
    ev = {k: {kk: v.get(kk) for kk in ('level', 'range') if v.get(kk)} for k, v in (s.get('evidence_contract') or {}).items()
          if isinstance(v, dict) and (v.get('level') or v.get('range'))}
    b = {'narration': s.get('narration'), 'line_meaning': s.get('line_meaning'), 'shot_idea': s.get('shot_idea'),
         'subject': subj.get('entity'), 'entity_type': subj.get('entity_type'), 'exact_required': subj.get('exact_required'),
         'era': subj.get('era') or idn.get('era'),
         # the plan's word on the period: only `required` makes another period a hard violation (WRONG_ERA)
         'era_level': era_level(s), 'truth_class': s.get('truth_class') or 'representative',
         'narrative_function': s.get('narrative_function'), 'dur_s': s.get('dur') or s.get('target_s'),
         # the plan's word on AI imagery: false rejects a picture or footage made by a generator, true lets it stand
         # with a penalty (scoring.verdict)
         'ai_allowed': s.get('ai_allowed'),
         'framing': s.get('framing'), 'motion_intent': s.get('motion_intent'),
         'hard_constraints': s.get('hard_constraints'), 'must_not': idn.get('must_not'),
         # must_show_any: the forms the must-show may take; one of them is enough
         'must_show': s.get('must_show') or idn.get('must_show'), 'must_show_any': idn.get('must_show_any'),
         'forbidden_literals': s.get('forbidden_literals'),
         'unit_must_avoid': ctx.get('must_avoid'), 'unit_must_preserve': ctx.get('must_preserve'),
         'soft_prefs': s.get('soft_prefs'), 'search_hints': s.get('search_hints'), 'evidence_contract': ev or None,
         # a document shot wants a page with printed words on it; doc_quote is what the plan expects to read there
         'document_shot': stills.is_document(s) or None, 'doc_quote': s.get('doc_quote'), 'doc_query': s.get('doc_query'),
         # what the other shots of this unit already show (those of the whole plan are checked by the scripts): a
         # take that overlaps one of these, or the same picture, is refused
         'used_by_other_shots': [{k: u[k] for k in ('shot_id', 'kind', 'title', 'url', 'in_s', 'out_s') if u.get(k) is not None}
                                 for u in d.get('used_elsewhere') or [] if u.get('same_unit')][:8],
         # a request that brought its own candidates: its rules (every one answered at the final judgement), its
         # scale and its stop
         'request': given.brief(d['given']) if d.get('given') else None}
    return {k: v for k, v in b.items() if v not in (None, [], {}, '')}


def write_result(sid, result):
    C.write_json(SS.shot_dir(sid) / 'result.json', result)
    C.write_json(C.out_dir() / C.safe_name(sid) / 'result.json', result)


def skill_commit():
    try:
        return (C.state_dir() / 'installed_commit').read_text(encoding='utf-8').strip() or None
    except OSError:
        return None


# ------------------------------------------------------------------ begin
def read_request(path):
    """A request that brings its own candidates (shot.py begin --given FILE), or the refusal that it holds none."""
    try:
        req = given.read(path)
    except OSError as e:
        C.emit({'ok': False, 'error': 'request_unreadable', 'detail': f'{type(e).__name__}: {C.scrub(str(e))[:160]}',
                'hint': 'Save the request word for word into a file and name that file with --given.'}, SS.EXIT_ERROR)
    if not req['candidates']:
        C.emit({'ok': False, 'error': 'no_candidates_in_request', 'file': req['file'],
                'hint': 'The file names no video. A request that brings its own candidates lists them one to a line, '
                        'each with its link: "1. https://www.youtube.com/watch?v=… — what it is — range: 02:00–02:20". '
                        'A shot whose request names no video is opened without --given and searched.'}, SS.EXIT_ERROR)
    return req


def cmd_begin(args):
    cfg = C.config()
    req = read_request(args.given) if args.given else None
    shot, ctx, exclude, limit_in, shot_no, scope = read_input(args, req)
    sid = shot.get('shot_id')
    if not sid:
        C.emit({'ok': False, 'error': 'shot_without_id'}, SS.EXIT_ERROR)
    if req and req.get('shot_id') and req['shot_id'] != sid:
        C.emit({'ok': False, 'error': 'request_is_for_another_shot', 'shot_id': sid, 'request_shot_id': req['shot_id'],
                'hint': 'The request names another shot than the one that was asked for. Open the shot the request '
                        'names (leave --shot-id out), or give the request of this shot.'}, SS.EXIT_ERROR)
    # a shot of a plan: what the plan's other shots already chose on this machine (not this shot's own earlier result)
    used = used_by_other_shots(scope, sid) if scope else None
    sdir = SS.shot_dir(sid)
    old = C.read_json(sdir / 'state.json')
    # The shot the plan (or the shot file) holds under this id is not the one the state was made for: what was found
    # for the earlier one is not this shot's answer, and what was read for it is of no use here. Nothing of it is
    # handed out; it is put aside below and the shot starts anew. A shot that is only what a request says of it
    # (--given without a plan) is not compared.
    fields = SS.changed(old, shot) if old and (args.plan or args.shot) else []
    # a request says how many media it wants ("at most ONE media"): one, unless it or the command names another number
    want = req['want'] if req and not args.min_media else wanted_media(args, cfg)
    reopened = None
    if req and old and not args.force and not fields:
        if old.get('status') == 'done':
            # its result stands, however it was found; the candidates of this request are looked at only when asked
            C.emit({'ok': True, 'shot_id': sid, 'shot_no': shot_no or old.get('shot_no'), 'cached': True,
                    'request_not_used': True, 'result': old.get('result'),
                    'answer': answer(shot_no or old.get('shot_no'), old.get('result')),
                    'hint': 'This shot was finished before, ' + ("from a request's candidates" if old.get('given')
                                                                 else 'by its own search')
                            + '. To look at the candidates of this request, begin again with --force: the earlier '
                              'result is then replaced.'})
        if not old.get('given'):
            C.emit({'ok': False, 'error': 'shot_open_without_request', 'shot_id': sid,
                    'hint': 'This shot is open and searches by itself. shot.py finish closes it; begin with --given '
                            "FILE --force starts it again from the request's candidates."}, SS.EXIT_ERROR)
    if old and old.get('status') == 'done' and old.get('lanes_allowed') and not args.force and not fields:
        before = answer(None, old.get('result'))
        if (want > before['wanted'] and before['count'] < want
                and before.get('stopped_by') not in ('exhausted', 'no_searchable_source')):
            # It was finished for fewer media than are asked for now: its result cannot answer this request. It is
            # opened again where it stopped: what it found stays, and it gets the time of a shot that wants this many.
            limit, cap = shot_limits(old['shot'], old['lanes_allowed'], cfg, want, args.time_limit or limit_in)
            old.update(status='running', result=None, running=None, want=want, last_event=time.time(),
                       limit_s=max(float(old.get('limit_s') or 0), limit),
                       video_cap_s=max(float(old.get('video_cap_s') or 0), cap))
            for lane_state_ in old['lanes'].values():
                lane_state_['no_time'] = False
            reopened = f"finished before for {before['wanted']} media with {before['count']} found; it now looks for {want}"
    if old and args.force and not fields:
        shutil.rmtree(sdir, ignore_errors=True)
        SS.clear_active(sid)
        old = None
    if old and old.get('status') == 'done' and not fields:
        C.emit({'ok': True, 'shot_id': sid, 'shot_no': shot_no or old.get('shot_no'), 'cached': True,
                'result': old.get('result'), 'answer': answer(shot_no or old.get('shot_no'), old.get('result')),
                'hint': 'This shot was finished before. Use begin --force to search again.'})
    other = SS.active_is_fresh(cfg)
    if other and other.get('shot_id') != sid:
        C.emit({'ok': False, 'error': 'busy', 'active_shot': other.get('shot_id'),
                'hint': 'Another shot is being worked on. Finish it (shot.py finish) before starting this one.'}, SS.EXIT_BUSY)
    moved = None
    if old and fields:
        run = SS.step_at_work(sid)
        if run:
            C.emit({'ok': False, 'error': 'step_running', 'shot_id': sid,
                    'running': {k: run.get(k) for k in ('step', 'lane', 'started')},
                    'hint': 'A step of the earlier shot of this id is still at work. Wait for it to return, then '
                            'begin again.'}, SS.EXIT_STEP_RUNNING)
        kept_in, problem = SS.put_aside(sid)
        moved = {'fields': fields,
                 # what the earlier shot of this id had come to: its result's status, or that it was still open
                 'earlier': (old.get('result') or {}).get('status') if old.get('status') == 'done' else 'open',
                 'kept_in': str(kept_in), 'not_moved': problem,
                 'note': 'The plan holds another shot under this id than the one that was worked on before. The '
                         'earlier result is kept aside and is not this shot\'s answer: the shot starts anew.'}
        moved = {k: v for k, v in moved.items() if v is not None}
        old, sdir = None, SS.shot_dir(sid)
    if old:
        s = SS.Shot(sid, old)
        s.tick()
        SS.set_active(sid)
        if shot_no and not old.get('shot_no'):
            old['shot_no'] = shot_no
        if args.min_media:
            old['want'] = want
        if used is not None:
            old['used_elsewhere'] = used
        s.emit({'ok': True, 'resumed': True, 'reopened': reopened, 'shot_no': old.get('shot_no'),
                'media_wanted': s.want(), 'media_ready': len(s.ready()), 'brief': brief(old), 'lanes': old['lanes_allowed'],
                'candidates': summary(s),
                'hint': (given.go_on(s) if old.get('given')
                         else 'Go on where the shot stopped: candidates not judged yet, the reserve, the next search '
                              'round, the other lane. shot.py finish names what is left.' if reopened
                         else 'Continue from the candidates above; finished steps are cached.')})
    if req:
        return begin_given(args, cfg, req, shot, ctx, exclude, limit_in, shot_no, used, want, moved)
    lanes = SS.lanes_for(shot, cfg)
    if not lanes:
        result = {'shot_id': sid, 'status': 'skipped', 'reason': 'no_searchable_source',
                  'wanted': want, 'count': 0, 'stopped_by': 'no_searchable_source',
                  'allowed_sources': shot.get('allowed_sources') or [], 'media': None, 'alternates': [],
                  'lanes': {'video': 'not_allowed', 'image': 'not_allowed'}, 'skill_commit': skill_commit(),
                  'finished_at': datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')}
        d = SS.new_state(shot, ctx, exclude, [], 0, 0)
        d.update(status='done', result=result, shot_no=shot_no)
        C.write_json(sdir / 'state.json', d)
        write_result(sid, result)
        C.emit({'ok': True, 'shot_id': sid, 'shot_no': shot_no, 'result': result, 'answer': answer(shot_no, result),
                **({'shot_changed': moved} if moved else {})})
    limit, cap = shot_limits(shot, lanes, cfg, want, args.time_limit or limit_in)
    d = SS.new_state(shot, ctx, list(exclude) + list(args.exclude or []), lanes, limit, cap)
    d.update(shot_no=shot_no, want=want, used_elsewhere=used or [])
    s = SS.Shot(sid, d)
    SS.set_active(sid)
    first = lanes[0]
    s.emit({'ok': True, 'resumed': False, 'shot_no': shot_no, 'media_wanted': want,
            'brief': brief(d), 'lanes': lanes, 'tier': d['tier'],
            # media the other shots of the plan already have; the scripts keep this shot off them
            'media_of_other_shots': len(used) if used else None,
            # the id had another shot before (the plan changed): where its result is kept, and in which fields
            **({'shot_changed': moved} if moved else {}),
            'next': f'search.py --lane {first}'})


def begin_given(args, cfg, req, shot, ctx, exclude, limit_in, shot_no, used, want, moved=None):
    """Open a shot whose request brings its own candidates. Nothing is searched for it: the videos of the request are
    its candidates, in the request's order, the reserve last. Only the video lane runs, whatever sources the plan
    allows, and the shot has time for every candidate (given.limit_for)."""
    sid = shot['shot_id']
    rows, left = given.admit(req, cfg, list(exclude) + list(args.exclude or []))
    if not rows:
        C.emit({'ok': False, 'error': 'no_usable_candidate', 'shot_id': sid, 'not_taken': left,
                'hint': 'None of the links of the request can be read by the video steps (see `why`). Nothing was '
                        'opened. Without --given the shot is searched.'}, SS.EXIT_ERROR)
    tier = 'hero' if shot.get('tier') == 'hero' else 'standard'
    limit = given.limit_for(tier, len(rows), cfg, args.time_limit or limit_in)
    d = SS.new_state(shot, ctx, list(exclude) + list(args.exclude or []), [SS.VIDEO], limit, limit)
    d.update(shot_no=shot_no, want=want, used_elsewhere=used or [], given=given.state(req, rows, left))
    if not args.plan and not args.shot:
        d['kept'] = []                       # the shot is only what the request says of it: nothing to compare a plan's shot with
    s = SS.Shot(sid, d)
    L = d['lanes'][SS.VIDEO]
    L.update(started=True, order=[s.new_cand(SS.VIDEO, **row) for row in rows])
    d['seen_keys'] = sorted(row['key'] for row in rows)
    SS.set_active(sid)
    cands = [dict({'id': cid}, title=s.d['cands'][cid]['title'][:90], url=s.d['cands'][cid]['url'],
                  **{k: v for k, v in given.card(s.d['cands'][cid]).items() if k != 'said'}) for cid in L['order']]
    s.emit({'ok': True, 'resumed': False, 'shot_no': shot_no, 'media_wanted': want, 'brief': brief(d),
            'lanes': [SS.VIDEO], 'tier': d['tier'],
            'media_of_other_shots': len(used) if used else None,
            **({'shot_changed': moved} if moved else {}),
            # the videos of the request, in its order; `look_first` is where the request says to look
            'candidates': cands, 'not_taken': left or None,
            'note': 'This shot looks only at the candidates of the request: nothing is searched and the image lane '
                    'does not run. What the request says about a video was written without a look at its frames; it '
                    'says where to look first. Only frames count.',
            'next': f"video_meta.py --cand {L['order'][0]}  (then what its answer names in `next`; the candidates in "
                    "the request's order, the reserve last)"})


# ------------------------------------------------------------------ status / plan
def summary(s):
    out = []
    for c in s.d['cands'].values():
        v = c.get('verdict') or {}
        row = {'id': c['cand_id'], 'state': c.get('state'), 'title': (c.get('title') or '')[:70], 'host': c.get('host')}
        if c.get('given'):
            row['no'] = c['given'].get('no')
        if v:
            row.update(score=v.get('score'), accepted=v.get('accepted'), reject_reason=v.get('reject_reason'))
        elif c.get('reject_reason'):
            row['reject_reason'] = c['reject_reason']
        out.append(row)
    return out


def cmd_status(args):
    s = SS.load(args.shot_id, wait=True)      # waits for a step that is at work (the command lock)
    run = s.d.get('running')
    s.emit({'ok': True, 'status': s.d['status'], 'brief': brief(s.d) if args.brief else None,
            'lanes': {k: {kk: v[kk] for kk in ('rounds_done', 'rounds_total', 'blocked', 'no_time')}
                      for k, v in s.d['lanes'].items()},
            'running': {k: run.get(k) for k in ('step', 'lane', 'started')} if run else None,
            'ready': [c['cand_id'] for c in s.ready()], 'media_wanted': s.want(), 'candidates': summary(s)})


def cmd_plan(args):
    cfg = C.config()
    with open(args.plan, encoding='utf-8') as f:
        plan = json.load(f)
    rows = []
    for no, (shot, _unit) in enumerate(plan_shots(plan), 1):
        sid = shot.get('shot_id')
        lanes = SS.lanes_for(shot, cfg)
        st = C.read_json(SS.shot_dir(sid) / 'state.json') if (C.state_dir() / 'shots' / C.safe_name(sid)).exists() else None
        # a state that was made for another shot of this id (the plan was written anew) is not this shot's: the shot
        # is still to do, and shot.py begin keeps the earlier result aside
        other = bool(st and SS.changed(st, shot))
        if other:
            st = None
        res = (st or {}).get('result') or {}
        rows.append({'no': no, 'shot_id': sid, 'tier': 'hero' if shot.get('tier') == 'hero' else 'standard', 'lanes': lanes,
                     'state': (st or {}).get('status') or 'pending', 'result': res.get('status'),
                     **({'changed': True} if other else {})})
    rows.sort(key=lambda r: (r['state'] == 'done', r['tier'] != 'hero'))
    todo = [r for r in rows if r['state'] != 'done']
    changed = sum(1 for r in rows if r.get('changed'))
    C.emit({'ok': True, 'total': len(rows), 'done': len(rows) - len(todo), 'todo': len(todo),
            **({'changed': changed,
                'note': f'Shots of this plan whose id an earlier plan used for another shot: {changed} (`changed`). '
                        'What was found then is not their answer: they count as not done, and shot.py begin keeps '
                        'the earlier result aside and starts them anew.'} if changed else {}),
            'next': todo[0]['shot_id'] if todo else None, 'shots': rows if args.all else todo[:40]})


# ------------------------------------------------------------------ shortlist
def unseen_mark(c):
    """What a video's reject reason ends in when no frame of it was looked at: it was ruled out by its title (never
    read) or by its metadata (read, but no sheet was made). '' when its frames were seen, and for pictures."""
    # frames are seen on the sheets of video_coarse.py or on those of video_fine.py: windows can be named without a
    # coarse pass (around subtitle hits, beside a stretch another shot has), and a real shot went from the metadata
    # straight to the fine frames
    if c.get('lane') != SS.VIDEO or c.get('coarse') or c.get('fine'):
        return ''
    return ' (by title)' if c.get('state') == 'new' else ' (by metadata)'


def unseen_rank(reason):
    """0 for a candidate that was looked at, 1 for one ruled out by its metadata, 2 by its title or thumbnail."""
    reason = str(reason or '')
    return 2 if reason.endswith(('(by title)', '(by thumbnail)')) else 1 if reason.endswith('(by metadata)') else 0


def hold_for_reading(s, cands, kept):
    """Of the unread video candidates a `--reject-rest` would dismiss, the ones that stay unread instead: their
    titles name the shot's subject, and the time left pays for a look at them. Best match first.

    Guidance alone did not do this: shots closed with 91 and 150 s left after dismissing demos of the very kind of
    machine they wanted. How many stay follows the clock: what the shot has spent per video it read so far (between
    20 and 60 s; `video.read_on.cost_s` before two were read), after `reserve_s` is set aside for the fine frames and
    the clip of a video that fits. Those the judge kept by name (`kept`) take the room first."""
    v = s.cfg['video'].get('read_on') or {}
    read = len([c for c in s.cands(SS.VIDEO) if 'max_height' in c])       # video_meta.py writes it for every video read
    cost = min(60.0, max(20.0, s.used() / read)) if read >= 2 else float(v.get('cost_s') or 40)
    room = min(int(v.get('max') or 5), int((s.remaining(SS.VIDEO) - float(v.get('reserve_s') or 0)) / cost)) - kept
    if room <= 0:
        return []
    scored = [(searx.names_subject(c.get('title'), s.d['shot']), c) for c in cands]
    return [c for hits, c in sorted(scored, key=lambda x: -x[0]) if hits][:room]


def cmd_shortlist(args):
    s = SS.load(args.shot_id, wait=True)      # waits for a step that is at work (the command lock)
    keep = [x.strip() for x in (args.keep or '').split(',') if x.strip()]
    rejects = {}
    for item in (args.reject or '').split(','):
        if item.strip():
            cid, _, code = item.strip().partition(':')
            rejects[cid.strip()] = (code.strip() or 'WRONG_SUBJECT').upper()
    rest = (args.reject_rest or '').strip().upper()
    if args.lane == SS.VIDEO and s.d.get('given') and (keep or rest):
        s.emit({'ok': False, 'error': 'candidates_were_given',
                'hint': 'The request names the candidates of this shot and their order, and each of them is looked '
                        'at: none is kept ahead of the others or dismissed with the rest. '
                        + given.go_on(s)}, SS.EXIT_ERROR)
    if args.lane == SS.VIDEO:
        for cid in keep:
            s.cand(cid)
        if keep:
            s.d['lanes'][SS.VIDEO]['order'] = keep
        for cid, code in rejects.items():
            c = s.cand(cid)
            c.update(state='rejected', reject_reason=f'judge:{code}' + unseen_mark(c))
        gone, held = [], []
        if rest:                                     # the titles alone rule them out: nothing is downloaded for them
            others = [c for c in s.cands(SS.VIDEO, 'new') if c['cand_id'] not in keep]
            unread_kept = len([cid for cid in keep if s.cand(cid).get('state') == 'new'])
            held = [c['cand_id'] for c in hold_for_reading(s, others, unread_kept)]
            for c in others:
                if c['cand_id'] not in held:
                    c.update(state='rejected', reject_reason=f'judge:{rest} (by title)')
                    gone.append(c['cand_id'])
            if held:                                 # they are read after the ones the judge kept
                s.d['lanes'][SS.VIDEO]['order'] = keep + held
        first = (keep + held)[:2]
        s.emit({'ok': True, 'order': keep, 'rejected_by_title': len(gone) or None,
                # unread candidates whose titles name the shot's subject, left in place because there is time for them
                'held_for_reading': held or None,
                'note': (f'{len(held)} unread candidates name the subject of this shot and there is time to look at '
                         'them: they were not dismissed. Read them (video_meta.py, then their frames). One whose title '
                         'shows another kind of video (a repair, an explainer, a sound effect) is dismissed by name, with '
                         'its reason: shot.py shortlist --lane video --reject vNN:CODE,vNN:CODE') if held else None,
                'next': f'video_meta.py --cand {" ".join(first)}' if first else 'search.py --lane video --queries "…" (if a '
                        'round is left), the image lane, or shot.py finish'})
    top = int(s.cfg['image']['confirm_top'])
    done = []
    for rank, cid in enumerate(keep):
        c = s.cand(cid)
        if c.get('state') in ('blocked', 'rejected', 'ready'):
            continue
        c.update(state='shortlisted', rank=rank)
        done.append(cid)
    for cid, code in rejects.items():
        c = s.cand(cid)
        if c.get('state') not in ('ready', 'blocked'):
            c.update(state='rejected', reject_reason=f'judge:{code}')
    for c in s.cands(SS.IMAGE, 'thumbed'):
        if rest:                                     # nothing else on the sheets is worth a download
            c.update(state='rejected', reject_reason=f'judge:{rest} (by thumbnail)')
        else:
            c['state'] = 'reserve'
    s.emit({'ok': True, 'shortlisted': done, 'reserve': [c['cand_id'] for c in s.cands(SS.IMAGE, 'reserve')],
            # pictures found and not laid out yet: the next sheet costs no search
            'still_unread': len(s.cands(SS.IMAGE, 'new')) or None,
            'next': (f'image_full.py --cand {" ".join(done[:top])}' if done
                     else '; or '.join(s.image_left()) or 'shot.py finish')})


# ------------------------------------------------------------------ judge
def parse_t(x):
    """'83.5' or '1:23.5' or '1:02:03' → seconds."""
    x = str(x).strip()
    sec = 0.0
    for part in x.split(':'):
        sec = sec * 60 + float(part)
    return sec


def parse_windows(text):
    out = []
    for item in str(text or '').split(','):
        item = item.strip()
        if not item:
            continue
        a, sep, b = item.partition('-')
        if not sep:
            raise ValueError(f'window "{item}" is not a-b')
        a, b = parse_t(a), parse_t(b)
        if b > a:
            out.append([round(a, 2), round(b, 2)])
    return out


def yes(v):
    return None if v is None else str(v).strip().lower() in ('yes', 'y', 'true', '1')


def yes_or_no(v):
    """True for yes, False for no, None for anything else: an answer that must be one of the two."""
    word = str(v if v is not None else '').strip().lower()
    return True if word in ('yes', 'y', 'true', '1') else False if word in ('no', 'n', 'false', '0') else None


def judge_input(args):
    return {'scores': {'narrative_fidelity': args.nf, 'factual_integrity': args.fi, 'editorial_quality': args.eq,
                       'technical_feasibility': args.tf},
            'usable_as': args.usable_as, 'hard': args.hard, 'soft': args.soft, 'observation': args.obs,
            'source_kind': args.source_kind, 'ai_imagery': yes(args.ai_imagery), 'crop169': yes(args.crop169),
            'text_readable': yes(args.text_readable)}


def cmd_judge(args):
    s = SS.load(args.shot_id, wait=True)      # waits for a step that is at work (the command lock)
    c = s.cand(args.cand)
    cfg, shot = s.cfg, s.d['shot']
    if c.get('state') == 'blocked':
        s.emit({'ok': False, 'error': 'candidate_blocked', 'reason': c.get('reject_reason'),
                'hint': 'This file failed a measured quality gate. It cannot be used for this shot.'}, SS.EXIT_ERROR)

    if args.stage == 'coarse':
        if c['lane'] != SS.VIDEO:
            s.emit({'ok': False, 'error': 'wrong_stage', 'hint': 'coarse is a video stage; images use --stage full.'}, SS.EXIT_ERROR)
        if args.reject:
            # no sheet was made for it: the judge has read its title and description and seen no frame. The reason
            # says so, so that a result shows which videos were looked at
            mark = unseen_mark(c)
            if not mark and not (args.obs or '').strip():
                # its frames were looked at: one line on what they showed goes into the result. Six videos of a real
                # shot were rejected with the same code and no word on what was seen in them
                s.emit({'ok': False, 'error': 'obs_needed',
                        'hint': 'Add --obs "…": one line on what the frames of this video show and why it does not '
                                'serve the shot. The result carries it next to the reason.'}, SS.EXIT_ERROR)
            said = None
            if args.rules:                           # the rules of the request this video fails, when the judge names them
                said, refusal = given.check(s.d.get('given') or {}, args.rules, need_all=False)
                if refusal:
                    s.emit(dict({'ok': False}, **refusal), SS.EXIT_ERROR)
            c.update(state='rejected', reject_reason='judge:' + ','.join(scoring.codes(args.reject)) + mark,
                     observation=args.obs, **({'rules': said} if said else {}))
            s.emit({'ok': True, 'cand': c['cand_id'], 'state': 'rejected', 'frames_seen': not mark,
                    'note': ('Rejected without a look at its frames; the result will say "by metadata". That is right '
                             'for another subject or another kind of video. A video of the right kind is looked at '
                             'first: video_coarse.py.') if mark else None,
                    'next': given.go_on(s) if s.d.get('given') else 'next candidate (video_meta.py) or shot.py status'})
        try:
            wins = parse_windows(args.windows)
        except ValueError as e:
            s.emit({'ok': False, 'error': 'bad_windows', 'detail': str(e)}, SS.EXIT_ERROR)
        if not wins:
            s.emit({'ok': False, 'error': 'no_windows', 'hint': 'Give --windows a-b[,c-d] in source seconds, or --reject CODE.'}, SS.EXIT_ERROR)
        v, dur = cfg['video'], float(c.get('duration_s') or 0)
        clean = []
        for a, b in wins[:int(v['max_windows'])]:
            b = min(b, a + float(v['window_max_s']))
            if dur:
                a, b = min(a, max(0.0, dur - 1)), min(b, dur)
            if b - a >= 1:
                clean.append([round(a, 2), round(b, 2)])
        c.update(windows=clean, state='windowed', coarse_observation=args.obs)
        used = s.used_takes(c['key'])
        s.emit({'ok': True, 'cand': c['cand_id'], 'windows': clean,
                # stretches of this video that are already the clip of another shot of the plan
                'used_in_other_shots': used or None,
                'note': 'Keep --in/--out of your take outside the stretches in used_in_other_shots.' if used else None,
                'next': 'video_fine.py --cand ' + c['cand_id'] + ''.join(f' --window {a}-{b}' for a, b in clean)})

    j = judge_input(args)
    if args.stage == 'final':
        if c['lane'] != SS.VIDEO:
            s.emit({'ok': False, 'error': 'wrong_stage', 'hint': 'final is a video stage; images use --stage full.'}, SS.EXIT_ERROR)
        fine = c.get('fine') or []
        if not fine:
            s.emit({'ok': False, 'error': 'no_fine_frames', 'hint': f'Run video_fine.py --cand {c["cand_id"]} first.'}, SS.EXIT_ERROR)
        hard_only = bool(scoring.codes(args.hard)) and args.t_in is None
        g = s.d.get('given') or {}
        said = None
        if g.get('hard') or g.get('soft') or args.rules:
            # The request's own rules. A take is not scored on part of them: without an answer to every H and every
            # S the judgement is refused. (A judgement that only names a hard code needs none.)
            said, refusal = given.check(g, args.rules, need_all=not hard_only)
            if refusal:
                s.emit(dict({'ok': False}, **refusal), SS.EXIT_ERROR)
        if not hard_only:
            if args.t_in is None or args.t_out is None:
                s.emit({'ok': False, 'error': 'no_in_out', 'hint': 'Give --in and --out (source seconds) of the take.'}, SS.EXIT_ERROR)
            a, b = parse_t(args.t_in), parse_t(args.t_out)
            sec = next((f for f in fine if f['t0'] - 0.05 <= a and b <= f['t1'] + 0.05), None)
            if not sec or b <= a:
                s.emit({'ok': False, 'error': 'in_out_outside_fine_sections',
                        'sections': [[f['t0'], f['t1']] for f in fine],
                        'hint': 'The take must lie inside one section you looked at.'}, SS.EXIT_ERROR)
            inside = [t for t in sec.get('cuts') or [] if a + 0.2 < t < b - 0.2]
            if inside and not args.allow_cut:
                s.emit({'ok': False, 'error': 'cut_inside_take', 'cuts': inside, 'takes': sec.get('takes'),
                        'hint': 'Choose --in/--out inside one continuous take, or add --allow-cut when the cut is intended.'},
                       SS.EXIT_ERROR)
            b = min(b, a + float(cfg['video']['clip_max_s']))
            full = s.source_full(c['key'])
            if full:                                 # one source video serves a few shots of a plan, not many
                c.update(state='rejected', reject_reason=f'source_used_in_{len(full)}_shots')
                s.emit({'ok': False, 'error': 'source_used_in_other_shots', 'shots': full,
                        'hint': 'This video already serves as many shots of the plan as one source may '
                                '(video.max_shots_per_source). Go on to another video.'}, SS.EXIT_ERROR)
            clash = s.used_takes(c['key'], a, b)
            if clash:                                # one stretch of film does not serve two shots of a plan
                s.emit({'ok': False, 'error': 'take_used_in_another_shot', 'used': clash,
                        'hint': 'This stretch of the video is already the clip of another shot of the plan. Choose '
                                '--in/--out outside it (another take of the same video is fine), or go on to another '
                                'candidate.'}, SS.EXIT_ERROR)
            j.update(in_s=round(a, 2), out_s=round(b, 2))
        if said and said['failed']:                  # an H rule of the request that the frames do not meet rejects
            j['hard'] = scoring.codes(j.get('hard')) + [f'RULE_{k}' for k in said['failed']]
        v = scoring.verdict(shot, c, j, cfg)
        if said:
            # the request's points next to the skill's own verdict: the floors of the scores decide whether the take
            # is accepted, the points whether the shot can stop on it (Shot.enough) and which accepted take is best
            v['rules'] = dict(said, reaches_bar=given.reaches(g, said, v['accepted']))
        c.update(verdict=v, state='accepted' if v['accepted'] else 'rejected')
        after = (' (' + given.go_on(s) + ')') if g else ''
        s.emit({'ok': True, 'cand': c['cand_id'], 'verdict': v,
                'next': f'video_clip.py --cand {c["cand_id"]}' if v['accepted']
                        else 'another take of this video, or the next candidate' + after})

    # stage == 'full' (images)
    if c['lane'] != SS.IMAGE:
        s.emit({'ok': False, 'error': 'wrong_stage', 'hint': 'full is an image stage; videos use coarse then final.'}, SS.EXIT_ERROR)
    if c.get('state') not in ('full', 'ready', 'rejected') or not c.get('file'):
        s.emit({'ok': False, 'error': 'no_full_image', 'hint': f'Run image_full.py --cand {c["cand_id"]} first.'}, SS.EXIT_ERROR)
    # Was the picture made by an AI image generator? The judge says so for every picture it scores. (A hero shot of
    # a real plan got a generated picture as its first choice, 0.812: the judge had written "small sparkle mark at
    # lower right edge", the mark of the generator, and nothing had asked what it was. Said, the picture would have
    # stood at 0.612, under the floor.) A judgement that names a hard code rejects without it.
    ai = yes_or_no(args.ai_imagery)
    if ai is None and not scoring.codes(args.hard):
        s.emit({'ok': False, 'error': 'ai_imagery_unanswered', 'cand': c['cand_id'], 'said': args.ai_imagery,
                'ai_allowed': shot.get('ai_allowed'),
                'hint': 'Say whether this picture was made by an AI image generator: add --ai-imagery yes or '
                        '--ai-imagery no. Look at the full picture before you answer: a generator\'s mark in a corner '
                        '(a small four-pointed star, a strip of coloured squares, the words "AI generated"), a page or '
                        'title that says so, a scene that is staged too cleanly, lettering or dials that fall apart '
                        'when read. A picture you cannot tell of is answered with no and a word on it in --obs.'},
               SS.EXIT_ERROR)
    j['ai_imagery'] = ai
    other = s.used_picture(c.get('dhash'), [c.get('url'), c.get('img_src')], int(cfg['image']['thumb_dup_hamming']))
    if other:                                        # one picture does not serve two shots of a plan
        c.update(state='rejected', reject_reason=f'used_in_shot:{other}')
        s.emit({'ok': False, 'error': 'picture_used_in_another_shot', 'shot_id': other,
                'hint': 'This picture was already chosen for another shot of the plan. Judge another one.'}, SS.EXIT_ERROR)
    v = scoring.verdict(shot, c, j, cfg)
    c.update(verdict=v, state='ready' if v['accepted'] else 'rejected')
    p = s.progress()
    # what the lane can still do, cheapest first: full pictures waiting, the reserve, pictures not laid out, a new round
    left = '; or '.join(s.image_left())
    if p['stop_lane']:
        nxt = 'shot.py finish'
    elif p['media_ready'] < p['media_wanted'] and p['media_wanted'] > 1:
        nxt = f"{p['media_ready']} of {p['media_wanted']} media are ready: " + (left or 'shot.py finish')
    elif v['accepted']:
        nxt = (left + '; or ' if left else '') + 'shot.py finish'
    else:
        nxt = left or 'shot.py finish'
    s.emit(dict({'ok': True, 'cand': c['cand_id'], 'verdict': v}, **p, next=nxt))


# ------------------------------------------------------------------ finish
def lane_outcome(s, lane):
    if lane in s.d['lanes_allowed'] and s.ready(lane):
        return 'found'
    return lane_state(s, lane)


def lane_state(s, lane):
    """What a lane could still do, whether or not it has found something: not_allowed, not_run, blocked, time_limit,
    none (nothing is left to do) or incomplete."""
    d = s.d
    if lane not in d['lanes_allowed']:
        return 'not_allowed'
    L = d['lanes'][lane]
    if not L['started']:
        return 'not_run'
    if s.cands(lane, 'source_blocked'):
        return 'blocked'
    cheapest = min(float(v) for v in s.cfg['time']['step_cost_s'].values())
    if L['no_time'] or s.remaining(lane) < cheapest:
        return 'time_limit'
    pending = s.cands(lane, VIDEO_PENDING if lane == SS.VIDEO else IMAGE_PENDING)
    # a shot whose request brought its candidates has no search round: its list is all there is
    searched_out = bool(d.get('given')) or (L['rounds_total'] and L['rounds_done'] >= L['rounds_total'])
    if searched_out and not pending:
        # unread video candidates are work left, however many videos were read: the clock ends a shot, a count of
        # videos does not. (Six read used to close the lane: a shot ended `exhausted` with 49 unread and 164 s left.)
        return 'incomplete' if lane == SS.VIDEO and s.cands(lane, 'new') else 'none'
    return 'incomplete'


def work_left(s, outcomes):
    """What a shot that has fewer media than it wants could still do in the time it has, as one hint per unfinished
    lane. `outcomes` = lane_state() per lane."""
    d, cfg = s.d, s.cfg
    cheapest = min(float(v) for v in cfg['time']['step_cost_s'].values())
    todo = []
    for lane in d['lanes_allowed']:
        if outcomes[lane] not in ('incomplete', 'not_run') or s.remaining(lane) < cheapest:
            continue
        L = d['lanes'][lane]
        rounds = f"round {L['rounds_done'] + 1} of {L['rounds_total']}"
        if outcomes[lane] == 'not_run':
            todo.append(f'the {lane} lane was not started: search.py --lane {lane}')
        elif lane == SS.VIDEO:
            half = [c['cand_id'] for c in s.cands(lane, VIDEO_PENDING)]
            new = [c['cand_id'] for c in s.cands(lane, 'new')]
            if half:
                todo.append(f"video {', '.join(half[:4])}: look at their frames and judge them (video_coarse.py, then "
                            f'video_fine.py); shot.py judge --cand {half[0]} --stage coarse --reject CODE when '
                            'nothing in them fits')
            elif new and d.get('given'):
                todo.append(f'{len(new)} candidates of the request were not looked at: ' + given.go_on(s)
                            + '. A candidate whose frames show nothing that serves is rejected with shot.py judge '
                              '--cand vNN --stage coarse --reject CODE --obs "what the frames show"')
            elif new:
                todo.append(f'{len(new)} video candidates were never read: read the ones whose titles name the right '
                            f'kind of thing (video_meta.py --cand {new[0]}, then their frames). Only another subject '
                            'or another kind of video is dismissed by its title: shot.py shortlist --lane video '
                            '--keep vNN,vNN --reject-rest OFF_INTENT')
            else:
                todo.append(f'video search {rounds} was not run: search.py --lane video --queries "…"')
        else:
            half = [c['cand_id'] for c in s.cands(lane, IMAGE_PENDING)]
            if half:
                todo.append(f"picture {', '.join(half[:4])}: image_full.py, then shot.py judge --stage full "
                            '(or shot.py shortlist --reject …)')
            elif s.cands(lane, 'thumbed'):
                todo.append('the thumbnail sheets were not answered: shot.py shortlist --lane image --keep … '
                            '(or --reject-rest WRONG_SUBJECT when nothing on them fits)')
            elif (last := [c for c in s.cands(lane) if c.get('round') == L['rounds_done']]) and \
                    all(c.get('state') == 'new' for c in last):
                todo.append('the pictures of the last search round were never looked at: image_thumbs.py')
            else:
                todo.append(f'image search {rounds} was not run: search.py --lane image --queries "…"')
    return todo


MEDIA_FILE = re.compile(r'^(clip|image)(_\d+)?\.\w+$')


def media_entry(s, c, copy_to=None, n=1):
    """One media of the result. With copy_to its file is copied there: the first as clip.mp4 / image.jpg, the nth as
    clip_n.mp4 / image_n.jpg."""
    v = c.get('verdict') or {}
    e = {'cand_id': c['cand_id'], 'kind': c['lane'], 'source_url': c.get('url'), 'page_url': c.get('page_url'),
         'title': c.get('title'), 'host': c.get('host'), 'engine': c.get('engine'), 'score': v.get('score'),
         'usable_as': v.get('usable_as'), 'scores': v.get('scores'), 'soft_issues': v.get('soft_issues'),
         'observation': v.get('observation'), 'width': c.get('width'), 'height': c.get('height')}
    if c['lane'] == SS.VIDEO:
        e.update(key=f"{c['key']}@{v.get('in_s')}-{v.get('out_s')}", in_s=v.get('in_s'), out_s=v.get('out_s'),
                 clip_s=c.get('clip_s'), uploader=c.get('uploader'), upload_date=c.get('upload_date'),
                 source_kind=v.get('source_kind'), source_max_height=c.get('max_height'), fallback=c.get('clip_fallback'),
                 fallback_reason=c.get('clip_fallback_reason'))
    else:
        e.update(key=f"img:{int(c.get('dhash') or 0):016x}", eff_short=c.get('eff_short'), source=c.get('author'))
    src = c.get('file')
    if copy_to and src and pathlib.Path(src).exists():
        ext = pathlib.Path(src).suffix.lower() or ('.mp4' if c['lane'] == SS.VIDEO else '.jpg')
        dst = pathlib.Path(copy_to) / (('clip' if c['lane'] == SS.VIDEO else 'image') + (f'_{n}' if n > 1 else '') + ext)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + '.part')
        shutil.copyfile(src, tmp)
        tmp.replace(dst)
        e['file'] = str(dst)
    else:
        e['file'] = src
    return {k: v for k, v in e.items() if v is not None}


def cmd_finish(args):
    s = SS.load(args.shot_id)
    d = s.d
    if d['status'] == 'done':
        C.emit({'ok': True, 'shot_id': s.sid, 'cached': True, 'result': d.get('result'),
                'answer': answer(d.get('shot_no'), d.get('result'))})
    run = d.get('running')
    if run and s._step_alive(run):
        s.emit({'ok': False, 'error': 'step_running', 'hint': 'Wait for the running step, then finish.'}, SS.EXIT_STEP_RUNNING)
    ex = d.get('exclude_media') or []
    usable = []
    for c in s.ready():
        v = c.get('verdict') or {}
        key = f"{c['key']}@{v.get('in_s')}-{v.get('out_s')}" if c['lane'] == SS.VIDEO else c.get('key')
        if not any(str(e) and (str(e) == key or key.startswith(str(e)) or str(e) == c.get('url')) for e in ex):
            usable.append(c)
    want = s.want()
    # videos before pictures, each best first: a ready video wins over a better-scored picture
    chosen = [c for c in usable if c['lane'] == SS.VIDEO] + [c for c in usable if c['lane'] == SS.IMAGE]
    pick = chosen[0] if chosen else None
    outcomes = {lane: lane_outcome(s, lane) for lane in (SS.VIDEO, SS.IMAGE)}
    states = {lane: lane_state(s, lane) for lane in (SS.VIDEO, SS.IMAGE)}
    vals = [states[lane] for lane in d['lanes_allowed']]
    short = ('blocked' if 'blocked' in vals else 'time_limit' if 'time_limit' in vals
             else 'exhausted' if all(v == 'none' for v in vals) else 'incomplete')
    status, reason = (pick['lane'], None) if pick else ('not_found', short)
    # a shot with given candidates: did it stop on the request's bar, at the end of its list, or short of both
    stopped = (('bar_reached' if d['given'].get('bar') is not None else 'enough') if s.enough()
               else 'list_done' if short == 'exhausted' or (pick and not given.unread(s) and not s.cands(SS.VIDEO, VIDEO_PENDING))
               else short) if d.get('given') else None
    if len(chosen) < want and short == 'incomplete' and not args.force:
        todo = work_left(s, states)
        if todo:
            s.emit({'ok': False, 'error': 'work_left', 'time_left_s': round(float(d['limit_s']) - s.used(), 1),
                    'media_ready': len(chosen), 'media_wanted': want, 'todo': todo,
                    'hint': ('Nothing was found yet' if not chosen else f'Only {len(chosen)} of {want} media are ready')
                            + ' and there is time. Do what `todo` names, then finish. '
                              'shot.py finish --force stops here; the result will then say "incomplete".'}, SS.EXIT_ERROR)
    out_shot = C.out_dir() / C.safe_name(s.sid)
    if out_shot.is_dir():                            # media of an earlier run of this shot are not part of this result
        for old_file in out_shot.iterdir():
            if old_file.is_file() and MEDIA_FILE.match(old_file.name):
                old_file.unlink(missing_ok=True)
    # the candidates that were looked at come first: the list holds 40, and a shot can dismiss more than that by title
    rejected = sorted(({k: v for k, v in {
        'cand_id': c['cand_id'], 'kind': c['lane'], 'engine': c.get('engine'), 'url': c.get('url'),
        'title': (c.get('title') or '')[:90],
        'reason': (c.get('verdict') or {}).get('reject_reason') or c.get('reject_reason'),
        # what the judge saw: the words given with the rejection, or with the scores that did not pass
        # (400 characters: at 200 the sentence that said why a clip fell short was cut in the middle)
        'observation': str((c.get('verdict') or {}).get('observation') or c.get('observation') or '')[:400] or None,
    }.items() if k != 'observation' or v} for c in s.cands(state=('rejected', 'blocked', 'source_blocked'))),
                      key=lambda r: unseen_rank(r['reason']))
    unseen = [unseen_rank(r['reason']) for r in rejected]
    rejected_total, rejected = len(rejected), rejected[:40]
    unread = [{'cand_id': c['cand_id'], 'kind': c['lane'], 'engine': c.get('engine'), 'url': c.get('url'),
               'title': (c.get('title') or '')[:90], 'state': c.get('state')}
              for c in s.cands(state=('new', 'thumbed', 'reserve', 'shortlisted', 'meta', 'coarse', 'windowed', 'fine',
                                      'full', 'accepted'))]
    unread_total, unread = len(unread), unread[:10]
    timed = any(L.get('no_time') for L in d['lanes'].values()) or float(d['limit_s']) - s.used() <= 0
    result = {
        'shot_id': s.sid, 'status': status, 'reason': reason,
        # wanted media, how many of them were found, and why the shot stopped: enough, or what kept it short
        'wanted': want, 'count': min(len(chosen), want), 'stopped_by': 'enough' if len(chosen) >= want else short,
        'media': media_entry(s, pick, out_shot) if pick else None,
        # the next best; those within `wanted` have their file in the out folder too (clip_2.mp4, image_3.jpg)
        'alternates': [media_entry(s, c, out_shot if n <= want else None, n)
                       for n, c in enumerate(chosen[1:], 2)][:max(4, want - 1)],
        'lanes': outcomes, 'rejected': rejected,
        # all rejected candidates, and how many of them were ruled out with no frame looked at
        'rejected_total': rejected_total, 'rejected_by_metadata': unseen.count(1), 'rejected_by_title': unseen.count(2),
        'unread': unread, 'unread_total': unread_total,
        # `youtube_backup`: the rounds in which the `youtube` engine gave nothing, and whether SerpApi stood in for it
        'search': {lane: {'rounds_done': L['rounds_done'], 'rounds_total': L['rounds_total'],
                          'queries': L.get('queries') or [], 'unresponsive_engines': L.get('unresponsive') or [],
                          # why each engine that did not answer did not (the last reason SearXNG gave for it)
                          **({'unresponsive_reasons': L['unresponsive_why']} if L.get('unresponsive_why') else {}),
                          **({'youtube_backup': L['backup']} if L.get('backup') else {}),
                          # the same for `google videos`, in the rounds video.google_backup names
                          **({'google_backup': L['google_backup']} if L.get('google_backup') else {}),
                          # stock footage (Pexels), per round, for a shot whose plan allows `stock_video`
                          **({'stock': L['stock']} if L.get('stock') else {}),
                          # Google Images through SerpApi, per image round of the engine groups it is asked in
                          **({'google_images': L['google_images']} if L.get('google_images') else {}),
                          # the rounds SearXNG gave no answer in, and whether it was started then
                          **({'searxng': L['searxng']} if L.get('searxng') else {})}
                   for lane, L in d['lanes'].items()},
        'time': {'limit_s': d['limit_s'], 'used_s': round(s.used(), 1), 'stopped_by': 'time_limit' if timed else None},
        # YouTube calls of the shot: how many were answered without a login, with one (an account cookie), through a
        # proxy or not at all, and how often the bot check refused a step
        'youtube': youtube_calls(d),
        'skill_commit': skill_commit(),
        'finished_at': datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'),
    }
    if d.get('given'):
        # what the request asked back: the chosen take with its rules and points, every candidate with what was read
        # of it and how it fared, and why the shot stopped (bar_reached, list_done, time_limit, blocked, incomplete)
        result['given'] = given.report(s, pick, stopped)
    d.update(status='done', result=result, running=None)
    write_result(s.sid, result)
    s.save()
    SS.clear_active(s.sid)
    # `answer` is the short form of `result`: the chosen media (a list) or that there is none
    C.emit({'ok': True, 'shot_id': s.sid, 'result_file': str(out_shot / 'result.json'), 'result': result,
            'answer': answer(d.get('shot_no'), result)})


# ------------------------------------------------------------------ cli
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('begin')
    p.add_argument('--shot')
    p.add_argument('--plan')
    p.add_argument('--shot-id')
    p.add_argument('--shot-no', type=int, help='with --plan: the number of the shot in the plan, counted from 1')
    p.add_argument('--min-media', type=int, help='media the shot should return (default result.min_media = 1)')
    p.add_argument('--given', metavar='FILE',
                   help='a request that brings its own candidates, saved word for word: the shot looks only at the '
                        'videos it names, in its order, and searches nothing')
    p.add_argument('--time-limit', type=float)
    p.add_argument('--exclude', nargs='*')
    p.add_argument('--force', action='store_true')
    p.set_defaults(fn=cmd_begin)

    p = sub.add_parser('plan')
    p.add_argument('--plan', required=True)
    p.add_argument('--all', action='store_true')
    p.set_defaults(fn=cmd_plan)

    p = sub.add_parser('status')
    p.add_argument('--shot-id')
    p.add_argument('--brief', action='store_true')
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser('shortlist')
    p.add_argument('--shot-id')
    p.add_argument('--lane', choices=[SS.VIDEO, SS.IMAGE], default=SS.IMAGE)
    p.add_argument('--keep')
    p.add_argument('--reject')
    p.add_argument('--reject-rest', metavar='CODE',
                   help='reject every candidate not named in --keep: videos by their titles, pictures by their thumbnails')
    p.set_defaults(fn=cmd_shortlist)

    p = sub.add_parser('judge')
    p.add_argument('--shot-id')
    p.add_argument('--cand', required=True)
    p.add_argument('--stage', choices=['coarse', 'final', 'full'], required=True)
    p.add_argument('--windows')
    p.add_argument('--reject')
    p.add_argument('--in', dest='t_in')
    p.add_argument('--out', dest='t_out')
    p.add_argument('--allow-cut', action='store_true')
    for k in ('nf', 'fi', 'eq', 'tf'):
        p.add_argument(f'--{k}', type=float, default=0.0)
    p.add_argument('--usable-as', default='none', choices=['evidence', 'representative', 'illustrative', 'none'])
    p.add_argument('--hard')
    p.add_argument('--soft')
    p.add_argument('--rules', help="a shot opened with --given: the answers to the request's rules, H1=y,H2=n,S1=2,S2=0")
    p.add_argument('--obs')
    p.add_argument('--source-kind', choices=['original', 'compilation', 'other'])
    p.add_argument('--ai-imagery')
    p.add_argument('--crop169')
    p.add_argument('--text-readable')
    p.set_defaults(fn=cmd_judge)

    p = sub.add_parser('finish')
    p.add_argument('--shot-id')
    p.add_argument('--force', action='store_true', help='finish although nothing was found and work and time are left')
    p.set_defaults(fn=cmd_finish)

    args = ap.parse_args()
    args.fn(args)


if __name__ == '__main__':
    main()
