"""The judge's numbers become a verdict here, by fixed rules, so every Muse applies the same thresholds."""
from __future__ import annotations

HARD = {'WRONG_SUBJECT', 'WRONG_MODEL', 'WRONG_ERA', 'WRONG_EVENT', 'MISLEADING_REPRESENTATION', 'FABRICATED_TEXT',
        'SPOILS_REVEAL', 'LICENSE_BLOCKED', 'UNSAFE_CONTENT'}
SOFT = {'LOW_RESOLUTION', 'WATERMARK', 'OFF_INTENT', 'WEAK_COMPOSITION', 'CONTINUITY_BREAK', 'INSUFFICIENT_PROVENANCE',
        'BURNED_IN_TEXT', 'LITERAL_KEYWORD'}
UA_RANK = {'none': 0, 'illustrative': 1, 'representative': 2, 'evidence': 3}
NEED_RANK = {'evidence': 3, 'representative': 2, 'illustrative': 1, 'symbolic': 1}
SCORE_KEYS = ('narrative_fidelity', 'factual_integrity', 'editorial_quality', 'technical_feasibility')


def codes(value):
    """'a, B' / ['a'] → ['A', 'B'] without blanks or NONE."""
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else str(value).replace(';', ',').split(',')
    out = []
    for x in items:
        x = str(x).strip().upper().replace(' ', '_')
        if x and x != 'NONE' and x not in out:
            out.append(x)
    return out


def clamp01(x):
    try:
        return max(0.0, min(1.0, float(x)))
    except (TypeError, ValueError):
        return 0.0


def accept(need, hard, usable_as, sc, cfg):
    """→ (ok, why). need = truth_class of the shot. The floor of the total (scoring.min_total) is verdict()'s."""
    if hard:
        return False, 'hard:' + ','.join(hard)
    need = need if need in NEED_RANK else 'representative'
    if UA_RANK.get(usable_as, 0) < NEED_RANK[need]:
        return False, f'usable_as {usable_as} < {need}'
    for key, floor in (cfg['scoring']['accept'].get(need) or {}).items():
        if sc[key] < float(floor):
            return False, f'{need} threshold: {key} {sc[key]} < {floor}'
    return True, None


def verdict(shot, cand, j, cfg):
    """j: the judge's input {scores{4}, usable_as, hard[], soft[], observation, source_kind, ai_imagery, in_s, out_s}.
    → verdict dict with accepted / reject_reason / score. Never raises on odd input."""
    scf = cfg['scoring']
    need = shot.get('truth_class') or 'representative'
    sc = {k: clamp01((j.get('scores') or {}).get(k)) for k in SCORE_KEYS}
    hard, soft = codes(j.get('hard')), codes(j.get('soft'))
    ua = str(j.get('usable_as') or 'none').lower()
    ua = ua if ua in UA_RANK else 'none'

    if 'INSUFFICIENT_PROVENANCE' in soft and need == 'evidence':
        hard.append('INSUFFICIENT_PROVENANCE')
    total = sum(float(w) * sc[k] for k, w in scf['weights'].items())
    for code, pen in scf['soft_penalty'].items():
        if code in soft:
            total -= float(pen)
    if 'OFF_INTENT' in soft and shot.get('narrative_function') == 'explanation':
        total -= float(scf['off_intent_explanation_penalty'])
        if need != 'evidence':
            hard.append('OFF_INTENT_EXPLANATION')

    # where the footage comes from (videos)
    if j.get('source_kind') == 'compilation':
        total -= float(scf['compilation_penalty'])
        soft.append('SECONDHAND_COMPILATION')
    if j.get('ai_imagery'):
        # The plan's own word comes first: `ai_allowed: false` rejects whatever the shot's truth class, `true` lets
        # the picture or the footage stand with a penalty, so that a real one wins where both are found. A plan that
        # does not say is read by the truth class, as before: evidence and representative shots take none.
        allowed = shot.get('ai_allowed')
        if allowed is False or (allowed is not True and need in ('evidence', 'representative')):
            hard.append('AI_IMAGERY_SOURCE')
        else:
            total -= float(scf['ai_imagery_penalty'])
            soft.append('AI_IMAGERY_SOURCE')

    usable_s = None
    if cand.get('lane') == 'video':
        v = cfg['video']
        mh = cand.get('max_height')
        if isinstance(mh, (int, float)) and mh:
            if mh < v['min_height']:
                hard.append(f"VIDEO_RESOLUTION_TOO_LOW:{int(mh)}p<{v['min_height']}p")
            elif mh < v['soft_height']:
                total -= float(v['lowres_penalty']) * (v['soft_height'] - mh) / max(1, v['soft_height'] - v['min_height'])
                soft.append('LOW_RESOLUTION_SOURCE')
        if j.get('in_s') is not None and j.get('out_s') is not None:
            usable_s = round(float(j['out_s']) - float(j['in_s']), 2)
            want = float(shot.get('dur') or shot.get('target_s') or 0)
            if usable_s < min(want or v['min_usable_s'], v['min_usable_s']):
                hard.append(f'TAKE_TOO_SHORT:{usable_s}s')
            elif want and usable_s < want:
                soft.append('SHORT_TAKE')
    else:
        im = cfg['image']
        eff = cand.get('eff_short')
        if isinstance(eff, (int, float)) and eff < im['eff_soft']:
            total -= float(im['eff_penalty']) * (im['eff_soft'] - eff) / max(1, im['eff_soft'] - im['eff_min'])
            soft.append(f'SOFT_UPSCALED_{int(eff)}')
        if cand.get('is_document') and j.get('text_readable') is False:
            hard.append('DOCUMENT_TEXT_UNREADABLE')
        if j.get('crop169') is False:
            soft.append('NO_16_9_CROP')

    hard = list(dict.fromkeys(hard))
    soft = list(dict.fromkeys(soft))
    ok, why = accept(need, hard, ua, sc, cfg)
    # The total has a floor of its own, whatever the truth_class. The floors of accept() look at one score each, and
    # the soft codes only move the total: a car clip with two channel mascots across the frame was accepted at a
    # total of 0.556, its narrative_fidelity standing exactly on the floor.
    floor = float(scf.get('min_total') or 0)
    if ok and round(total, 3) < floor:
        ok, why = False, f'total threshold: score {round(total, 3)} < {floor}'
    out = {'accepted': ok, 'reject_reason': why, 'score': round(total, 3), 'scores': sc, 'usable_as': ua,
           'hard_violations': hard, 'soft_issues': soft, 'observation': j.get('observation'), 'need': need}
    for k in ('in_s', 'out_s', 'source_kind', 'ai_imagery', 'crop169', 'text_readable'):
        if j.get(k) is not None:
            out[k] = j[k]
    if usable_s is not None:
        out['usable_s'] = usable_s
    return out
