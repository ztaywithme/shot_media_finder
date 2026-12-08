"""State of one shot: the clock, the step lock, lane budgets and candidates.

The clock counts working seconds, not wall time: the run time of every command in full, plus the pause between two
commands up to time.max_gap_s. A VM restart in the middle of a shot therefore costs at most max_gap_s of its limit.

One command at a time works on a shot (the command lock, take_lock()): every command reads the whole state, changes
it and writes the whole of it back, so two at once write over each other.
"""
from __future__ import annotations

import atexit
import json
import os
import shutil
import sys
import time

from . import common as C

VIDEO, IMAGE = 'video', 'image'
EXIT_ERROR, EXIT_NO_SHOT, EXIT_STEP_RUNNING, EXIT_NO_TIME, EXIT_BUSY = 1, 2, 3, 4, 5
USED_OVERLAP_S = 0.2        # two takes of one video share footage when they overlap by more than this
LOCK_SHORT_WAIT_S = 20      # a step waits this long for a short command (a judgement, a shortlist) in front of it
LOCK_MAX_AGE_S = 600        # a lock older than any command can run is nobody's
_LOCKS = []                 # lock files this process holds

KEEP_SHOT_KEYS = (
    'shot_id', 'narration', 'line_meaning', 'takeaway', 'subject', 'shot_idea', 'framing', 'composition',
    'motion_intent', 'truth_class', 'connection', 'allowed_sources', 'hard_constraints', 'soft_prefs', 'search_hints',
    'doc_query', 'doc_quote', 'identity', 'forbidden_literals', 'must_show', 'wish', 'dur', 'target_s', 'tier',
    'narrative_function', 'line_mode', 'evidence_contract',
    'compare',                  # the things a shot shows side by side, each with search hints of its own (search.py)
    'ai_allowed')               # the plan's word on pictures and footage made by an AI generator (scoring.verdict)

# What a shot asks for: the fields that say what is searched and what a clip or picture must show. A state and its
# result belong to the shot they were made for. A plan that is written anew can hold another shot under an id of the
# plan before it (one real plan kept 133 of 201 ids, every one of them with another subject): what the state folder
# holds under that id is then not this shot's answer (changed, put_aside).
ASK_KEYS = ('subject', 'shot_idea', 'search_hints', 'allowed_sources', 'hard_constraints', 'must_show', 'doc_query',
            'doc_quote', 'compare')
ASK_KEYS_ALWAYS_KEPT = tuple(k for k in ASK_KEYS if k != 'compare')     # kept of a shot since the first version


def shot_dir(sid):
    d = C.state_dir() / 'shots' / C.safe_name(sid)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _plain(v):
    """A value without what does not count when two shots are compared: runs of blanks, empty entries."""
    if isinstance(v, str):
        return ' '.join(v.split())
    if isinstance(v, dict):
        return {k: x for k, x in ((k, _plain(x)) for k, x in v.items()) if x not in (None, '', [], {})}
    if isinstance(v, (list, tuple)):
        return [x for x in (_plain(x) for x in v) if x not in (None, '', [], {})]
    return v


def asks(shot):
    """What a shot asks for, in a form two shots can be compared by → {field: value}, without the empty fields.
    Of `compare` only the things shown side by side count (the subject and the search hints of each), and of
    `allowed_sources` not the order."""
    out = {}
    for k in ASK_KEYS:
        v = shot.get(k)
        if k == 'compare':
            items = v.get('items') if isinstance(v, dict) else None
            v = [{a: it.get(a) for a in ('subject', 'search_hints')} for it in items or [] if isinstance(it, dict)]
        elif k == 'allowed_sources':
            v = sorted(str(x) for x in v or [])
        v = _plain(v)
        if v not in (None, '', [], {}):
            out[k] = v
    return out


def changed(d, shot):
    """The fields in which `shot` asks for something else than the shot the state `d` was made for; [] when it is
    the same shot. Only the fields the state kept of its shot are compared (`kept`): a state of a version that did
    not keep `compare` says nothing about it, and one whose shot was only what a request said of it (no plan) says
    nothing at all."""
    stored = d.get('shot') or {}
    if 'kept' in d:
        known = d['kept']
    elif d.get('given') and not stored.get('subject'):
        known = []                         # a state of before `kept`, made from a request alone: its shot has no subject
    else:
        known = [k for k in ASK_KEYS if k in ASK_KEYS_ALWAYS_KEPT or k in stored]
    was, now = asks(stored), asks(shot)
    return [k for k in ASK_KEYS if k in known and was.get(k) != now.get(k)]


def put_aside(sid):
    """Take what an earlier shot of this id left out of the way → (the folder it is kept in, what could not be
    moved or None). Kept under <state>/shots_earlier/<id>@<time>/: its state.json and result.json, and as `out` its
    folder of the out directory (the chosen media and their result.json). Its working files (sheets, thumbnails,
    downloads) are removed: they were made for another shot."""
    name = C.safe_name(sid)
    sdir, out = C.state_dir() / 'shots' / name, C.out_dir() / name
    stamp, n = time.strftime('%Y%m%d-%H%M%S'), 1
    dest = C.state_dir() / 'shots_earlier' / f'{name}@{stamp}'
    while dest.exists():
        n += 1
        dest = dest.with_name(f'{name}@{stamp}-{n}')
    dest.mkdir(parents=True)
    problem = None
    for file in ('state.json', 'result.json'):
        try:
            if (sdir / file).exists():
                shutil.copy2(sdir / file, dest / file)
        except OSError as e:
            problem = f'{file}: {type(e).__name__}'
    if out.is_dir():
        try:
            shutil.move(str(out), str(dest / 'out'))
        except OSError as e:               # it stays where it is; finish removes its media files, not its other files
            problem = f'out folder: {type(e).__name__}'
    shutil.rmtree(sdir, ignore_errors=True)
    clear_active(sid)
    return dest, problem


def _active_path():
    return C.state_dir() / 'active.json'


def active():
    return C.read_json(_active_path())


def set_active(sid):
    C.write_json(_active_path(), {'shot_id': sid, 'heartbeat': time.time()})


def clear_active(sid=None):
    a = active()
    if a and (sid is None or a.get('shot_id') == sid):
        try:
            os.remove(_active_path())
        except OSError:
            pass


def active_is_fresh(cfg=None):
    """True while some shot is being worked on (used by begin and by update.py apply)."""
    a = active()
    if not a:
        return None
    stale = (cfg or C.config())['time']['active_stale_s']
    return a if time.time() - float(a.get('heartbeat') or 0) < stale else None


def lanes_for(shot, cfg):
    allowed = set(shot.get('allowed_sources') or [])
    return [lane for lane in (VIDEO, IMAGE) if allowed & set(cfg['lanes'][lane])]


def limits_for(tier, lanes, cfg, override=None):
    t = cfg['time']
    tier = tier if tier in t['limits_s'] else 'standard'
    kind = 'both' if len(lanes) == 2 else lanes[0]
    limit = float(override) if override else float(t['limits_s'][tier][kind])
    if kind == 'both':
        default = float(t['limits_s'][tier]['both'])
        cap = float(t['video_cap_s'][tier]) * (limit / default)
    elif kind == VIDEO:
        cap = limit
    else:
        cap = 0.0
    return limit, round(cap, 1)


def new_state(shot, unit_context, exclude, lanes, limit, cap):
    return {
        'shot_id': shot['shot_id'], 'status': 'running', 'created': time.time(),
        'shot': {k: shot[k] for k in KEEP_SHOT_KEYS if k in shot},
        'kept': list(ASK_KEYS),            # the fields of what the shot asks for that this state can answer for (changed)
        'unit_context': unit_context or {}, 'exclude_media': list(exclude or []),
        'tier': 'hero' if shot.get('tier') == 'hero' else 'standard',
        'lanes_allowed': lanes, 'limit_s': limit, 'video_cap_s': cap,
        'used_s': 0.0, 'last_event': time.time(), 'running': None, 'steps': [],
        'lanes': {lane: {'rounds_done': 0, 'rounds_total': 0, 'blocked': False, 'no_time': False, 'started': False}
                  for lane in lanes},
        'cands': {}, 'seq': {'v': 0, 'i': 0}, 'seen_keys': [], 'result': None,
    }


def _youtube_tally():
    """ytdlp.tally() when the running script uses yt-dlp at all, else nothing."""
    module = sys.modules.get('smflib.ytdlp')
    return module.tally() if module else {}


class Step:
    """One guarded step. Use as a context manager; it frees the step lock and charges the clock on exit, and adds
    what the step's YouTube calls came to (ytdlp.tally) to the shot's count."""

    def __init__(self, shot, name, lane, timeout):
        self.shot, self.name, self.lane = shot, name, lane
        self.timeout = float(timeout)
        self.deadline = time.monotonic() + self.timeout
        self.note = None
        self.t0 = time.monotonic()
        self.yt0 = _youtube_tally()

    def left(self, margin=0.0):
        return max(0.0, self.deadline - time.monotonic() - margin)

    def __enter__(self):
        return self

    def __exit__(self, et, ev, tb):
        ok = et is None or (et is SystemExit and getattr(ev, 'code', 0) in (0, None))
        s = self.shot
        s.d['running'] = None
        s.d['steps'].append({'step': self.name, 'lane': self.lane, 'ok': bool(ok),
                             'dur': round(time.monotonic() - self.t0, 2), 'note': self.note})
        for key, n in _youtube_tally().items():
            if n - self.yt0.get(key, 0):
                total = s.d.setdefault('youtube', {})
                total[key] = int(total.get(key) or 0) + n - self.yt0.get(key, 0)
        if et is not None and et is not SystemExit:
            self.note = f'{et.__name__}: {ev}'
            s.d['steps'][-1]['note'] = self.note[:300]
            s.emit({'ok': False, 'error': 'step_failed', 'step': self.name, 'detail': C.scrub(self.note)[:400]},
                   code=EXIT_ERROR)
        s.save()
        return False


class Shot:
    def __init__(self, sid, d):
        self.sid, self.d = sid, d
        self.dir = shot_dir(sid)
        self.cfg = C.config()
        self._t0 = time.monotonic()
        self._charged = False

    # ---------------------------------------------------------------- persistence
    def save(self):
        C.write_json(self.dir / 'state.json', self.d)

    def sub(self, *parts):
        d = self.dir.joinpath(*parts)
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ---------------------------------------------------------------- clock
    def tick(self):
        """Start of a command: charge the pause since the previous command, capped."""
        now = time.time()
        gap = max(0.0, now - float(self.d.get('last_event') or now))
        run = self.d.get('running')
        if run and not self._step_alive(run):
            self.d['running'] = None           # a killed step: its time is inside the capped gap
        self.d['used_s'] = round(float(self.d.get('used_s') or 0) + min(gap, self.cfg['time']['max_gap_s']), 2)
        self.d['last_event'] = now

    def charge(self):
        """End of a command: charge its own run time in full."""
        el = time.monotonic() - self._t0
        self._t0 = time.monotonic()
        self.d['used_s'] = round(float(self.d['used_s']) + el, 2)
        self.d['last_event'] = time.time()

    def used(self):
        return float(self.d['used_s']) + (time.monotonic() - self._t0)

    def remaining(self, lane=None):
        """Seconds left for work in a lane (the last finalize_reserve_s are kept for writing the result)."""
        rem = float(self.d['limit_s']) - float(self.cfg['time']['finalize_reserve_s']) - self.used()
        if lane == VIDEO and IMAGE in self.d['lanes_allowed']:
            rem = min(rem, float(self.d['video_cap_s']) - self.used())
        return rem

    def clock(self):
        c = {'limit_s': self.d['limit_s'], 'used_s': round(self.used(), 1),
             'remaining_s': round(float(self.d['limit_s']) - self.used(), 1)}
        for lane in self.d['lanes_allowed']:
            c[f'{lane}_remaining_s'] = round(self.remaining(lane), 1)
        return c

    # ---------------------------------------------------------------- steps
    def _step_alive(self, run):
        return C.pid_alive(run.get('pid')) and time.time() - float(run.get('started') or 0) < float(
            run.get('timeout_s') or 0) + 30

    def step(self, name, lane):
        """→ Step, or answers with a refusal (step_running / no_time / lane_not_allowed / shot_done) and exits."""
        if self.d['status'] == 'done':
            self.emit({'ok': False, 'error': 'shot_done', 'hint': 'This shot already has a result. Run shot.py finish to print it.'},
                      code=EXIT_ERROR)
        if lane not in self.d['lanes_allowed']:
            self.emit({'ok': False, 'error': 'lane_not_allowed', 'lane': lane,
                       'hint': 'allowed_sources of this shot has no source for this lane.'}, code=EXIT_ERROR)
        run = self.d.get('running')
        if run and self._step_alive(run):
            self.emit({'ok': False, 'error': 'step_running', 'running': {k: run.get(k) for k in ('step', 'lane', 'started')},
                       'hint': 'Wait for the running step to return its result. Do not start another step.'},
                      code=EXIT_STEP_RUNNING)
        self.d['running'] = None
        t = self.cfg['time']
        cost, rem = float(t['step_cost_s'].get(name, 15)), self.remaining(lane)
        if rem < cost:
            self.d['lanes'][lane]['no_time'] = True
            hint = ('The video lane is out of time. Go to the image lane (search.py --lane image) or run shot.py finish.'
                    if lane == VIDEO and IMAGE in self.d['lanes_allowed'] else 'Out of time. Run shot.py finish now.')
            self.emit({'ok': False, 'error': 'no_time', 'step': name, 'needs_s': cost, 'hint': hint}, code=EXIT_NO_TIME)
        timeout = min(float(t['step_timeout_s'].get(name, 60)), rem)
        self.d['lanes'][lane]['started'] = True
        self.d['running'] = {'step': name, 'lane': lane, 'pid': os.getpid(), 'started': time.time(), 'timeout_s': timeout}
        self.save()
        return Step(self, name, lane, timeout)

    # ---------------------------------------------------------------- candidates
    def new_cand(self, lane, **fields):
        p = 'v' if lane == VIDEO else 'i'
        self.d['seq'][p] += 1
        cid = f"{p}{self.d['seq'][p]:02d}"
        self.d['cands'][cid] = dict(fields, cand_id=cid, lane=lane, state='new')
        return cid

    def cand(self, cid):
        c = self.d['cands'].get(cid)
        if not c:
            self.emit({'ok': False, 'error': 'unknown_candidate', 'cand': cid,
                       'known': sorted(self.d['cands'])[:60]}, code=EXIT_ERROR)
        return c

    def cands(self, lane=None, state=None):
        out = []
        for c in self.d['cands'].values():
            if lane and c['lane'] != lane:
                continue
            if state and c.get('state') not in (state if isinstance(state, (list, tuple, set)) else (state,)):
                continue
            out.append(c)
        return out

    def ready(self, lane=None):
        """Candidates that passed the judge and have their media file on disk, best first. In a shot whose request
        brought its own rules (smflib/given.py) the request's order comes first: a take that reaches its bar, then
        the points it gave; the skill's own score orders the rest."""
        def rank(c):
            v = c.get('verdict') or {}
            r = v.get('rules') or {}
            return (-int(bool(r.get('reaches_bar'))), -float(r.get('soft_total') or 0), -float(v.get('score') or 0))
        return sorted(self.cands(lane, 'ready'), key=rank)

    def want(self):
        """How many media this shot should return: 1 unless `shot.py begin --min-media N` asked for more."""
        return max(1, int(self.d.get('want') or 1))

    def enough(self):
        """The shot can stop: the wanted number of media is ready (videos and pictures count together) and the best
        of them reaches scoring.early_stop_score. With one media wanted this is the rule the lanes always had."""
        best = self.ready()
        if len(best) < self.want():
            return False
        if (self.d.get('given') or {}).get('bar') is not None:
            # the request names its own stop ("scores ≥ 8/12"): it stands in for early_stop_score. The take is
            # accepted by the skill's floors all the same, or it would not be ready.
            return bool((best[0]['verdict'].get('rules') or {}).get('reaches_bar'))
        return float(best[0]['verdict']['score']) >= float(self.cfg['scoring']['early_stop_score'])

    def progress(self):
        """For the answers of judge and video_clip: how far the shot is, and whether it can stop."""
        return {'media_ready': len(self.ready()), 'media_wanted': self.want(), 'stop_lane': self.enough()}

    def image_left(self):
        """What the image lane can still do, cheapest first, as the pieces of a `next` hint (join them with "; or ").
        Pictures that were found and never laid out cost one image_thumbs.py and no search. Hints used to name only
        the next search round: in a real shot round 2 was searched while 36 pictures of round 1 were unread."""
        top = int(self.cfg['image']['confirm_top'])
        L = self.d['lanes'][IMAGE]
        full = [c['cand_id'] for c in self.cands(IMAGE, 'full')]
        short = [c['cand_id'] for c in sorted(self.cands(IMAGE, 'shortlisted'), key=lambda c: c.get('rank', 99))]
        reserve = [c['cand_id'] for c in self.cands(IMAGE, 'reserve')]
        unread = len(self.cands(IMAGE, 'new'))
        ways = []
        if full:
            ways.append(f"judge the next full image ({', '.join(full[:top])})")
        if short:
            ways.append('image_full.py --cand ' + ' '.join(short[:top]))
        if reserve:
            ways.append('shortlist the next best from the reserve: shot.py shortlist --lane image --keep '
                        + ','.join(reserve[:top]))
        if unread:
            ways.append(f'pictures found and not laid out yet: {unread} (image_thumbs.py shows them, no search needed)')
        if not L.get('rounds_total') or L['rounds_done'] < L['rounds_total']:
            ways.append('search.py --lane image --queries "…" for the next round'
                        + (' (when the sheets showed the wrong kind of picture; its pictures are laid out before '
                           'the unread ones)' if unread else ''))
        return ways

    def read_max(self):
        """Videos to read before the next search round is asked for: two more for every media wanted beyond the
        first. It does not end a shot: after the last round the unread candidates are read while the clock allows."""
        return int(self.cfg['video']['deep_read_max']) + 2 * (self.want() - 1)

    # ---------------------------------------------------------------- media of the plan's other shots
    def used_takes(self, key, a=None, b=None):
        """Takes of this video that are already the clip of another shot of the plan (`used_elsewhere`, written by
        shot.py begin): all of them, or with a and b only the ones the take a-b overlaps. One stretch of film does
        not serve two shots; another take of the same video does. → [{'shot_id', 'in_s', 'out_s'}]"""
        out = []
        for u in self.d.get('used_elsewhere') or []:
            if u.get('kind') != VIDEO or u.get('key') != key or u.get('in_s') is None or u.get('out_s') is None:
                continue
            if a is None or min(float(b), float(u['out_s'])) - max(float(a), float(u['in_s'])) > USED_OVERLAP_S:
                out.append({'shot_id': u.get('shot_id'), 'in_s': u['in_s'], 'out_s': u['out_s']})
        return out

    def source_full(self, key):
        """The other shots of the plan that already have a clip of this video, when they are as many as one source
        video may serve (video.max_shots_per_source); else []. Three shots within 37 s of a film had taken 21 s of
        one 113-second video: nothing overlapped, and the film leaned on one small channel's work."""
        cap = int(self.cfg['video'].get('max_shots_per_source') or 0)
        shots = sorted({str(u.get('shot_id')) for u in self.d.get('used_elsewhere') or []
                        if u.get('kind') == VIDEO and key and u.get('key') == key})
        return shots if cap and len(shots) >= cap else []

    def without_used_up(self, cands):
        """Video candidates without those whose video is full (source_full). → (kept, number dropped)"""
        kept = [c for c in cands if not self.source_full(c.get('key'))]
        return kept, len(cands) - len(kept)

    def used_picture(self, dhash, urls, max_bits):
        """The other shot of the plan that already has this picture: the same address, or the same picture by its
        hash (at most max_bits apart). → shot id or None"""
        urls = {u for u in urls if u}
        for u in self.d.get('used_elsewhere') or []:
            if u.get('kind') != IMAGE:
                continue
            if u.get('url') in urls:
                return u.get('shot_id')
            if dhash is not None and u.get('dhash') is not None and bin(int(dhash) ^ int(u['dhash'])).count('1') <= max_bits:
                return u.get('shot_id')
        return None

    # ---------------------------------------------------------------- output
    def emit(self, payload, code=0):
        if not self._charged:
            self.charge()
            self._charged = True
        if self.d.get('status') == 'running':
            set_active(self.sid)
        self.save()
        out = {'shot_id': self.sid}
        out.update(payload)
        out['clock'] = self.clock()
        C.emit(out, code)


def _step_of(sid):
    """The step that works on the shot right now (its entry in the state), else None."""
    run = (C.read_json(shot_dir(sid) / 'state.json') or {}).get('running')
    if run and C.pid_alive(run.get('pid')) and time.time() - float(run.get('started') or 0) < float(
            run.get('timeout_s') or 0) + 30:
        return run
    return None


def step_at_work(sid):
    """The step that works on the shot right now, else None: asked before the shot's folder is moved (put_aside)."""
    return _step_of(sid)


def release():
    """Give back the command locks of this process (also done when the process ends)."""
    while _LOCKS:
        path = _LOCKS.pop()
        try:
            if (C.read_json(path) or {}).get('pid') == os.getpid():
                os.remove(path)
        except OSError:
            pass


def take_lock(sid, wait=False):
    """The command lock of a shot: held from here to the end of the process. → None when it is ours, else what is in
    the way ({'step', 'lane', 'started'} of a running step, or {'step': 'another command'}).

    A step that finds a step at work is refused at once, as before (`step_running`). With wait=True (a judgement, a
    shortlist, a status) the command waits for the step to end and then works on the state the step left: a
    rejection given while video_coarse.py was laying out another video was written over when that step ended, and
    the result did not have it. A step that finds a short command in front of it waits for that one.

    A lock whose process is gone, or older than any command can run, is nobody's."""
    path = shot_dir(sid) / 'command.lock'
    if _LOCKS and str(path) in [str(p) for p in _LOCKS]:
        return None
    t0, limit = time.monotonic(), float(LOCK_SHORT_WAIT_S)
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            holder = C.read_json(path)
            try:
                age = time.time() - os.path.getmtime(path)
            except OSError:
                continue                                   # gone in between: try again
            written = holder is not None or age > 3        # a lock file just made may not have its line yet
            if written and (not C.pid_alive((holder or {}).get('pid')) or age > LOCK_MAX_AGE_S):
                try:
                    os.remove(path)
                except OSError:
                    time.sleep(0.05)
                continue
            run = _step_of(sid)
            if run and not wait:
                return {k: run.get(k) for k in ('step', 'lane', 'started')}
            if run:
                limit = max(limit, float(run.get('timeout_s') or 0) + 30)
            if time.monotonic() - t0 > limit:
                return {k: run.get(k) for k in ('step', 'lane', 'started')} if run else {'step': 'another command'}
            time.sleep(0.2)
        except OSError:                                    # Windows, while the other process removes its lock
            if time.monotonic() - t0 > limit:
                return {'step': 'another command'}
            time.sleep(0.1)
        else:
            os.write(fd, json.dumps({'pid': os.getpid(), 't': time.time()}).encode())
            os.close(fd)
            if not _LOCKS:
                atexit.register(release)
            _LOCKS.append(path)
            return None


def load(sid=None, tick=True, wait=False):
    """The shot to work on: the given id, else the active one. A command (tick=True) takes the shot's command lock;
    wait=True: see take_lock(). tick=False only looks at the state and takes no lock."""
    if not sid:
        a = active()
        sid = a.get('shot_id') if a else None
    if not sid:
        C.emit({'ok': False, 'error': 'no_active_shot', 'hint': 'Start with: shot.py begin --shot <file>'}, EXIT_NO_SHOT)
    if not (shot_dir(sid) / 'state.json').exists():
        C.emit({'ok': False, 'error': 'unknown_shot', 'shot_id': sid}, EXIT_NO_SHOT)
    if tick:
        busy = take_lock(sid, wait)
        if busy:
            C.emit({'ok': False, 'error': 'step_running', 'shot_id': sid, 'running': busy,
                    'hint': 'Wait for the running step to return its result. Do not start another step.'},
                   EXIT_STEP_RUNNING)
    d = C.read_json(shot_dir(sid) / 'state.json')
    if not d:
        C.emit({'ok': False, 'error': 'unknown_shot', 'shot_id': sid}, EXIT_NO_SHOT)
    s = Shot(sid, d)
    if tick and d.get('status') == 'running':
        s.tick()
    return s
