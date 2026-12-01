"""WebVTT subtitles → timed cues, and the spans where the shot's words are spoken."""
from __future__ import annotations

import re

_T3 = re.compile(r'\s*(\d+):(\d\d):(\d\d)[.,](\d+)\s*-->')
_T2 = re.compile(r'\s*(\d\d):(\d\d)[.,](\d+)\s*-->')


def fmt_t(t):
    t = int(max(0, t))
    return f'{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}' if t >= 3600 else f'{t // 60}:{t % 60:02d}'


def parse(text):
    """→ [(seconds, text)]. Tags are stripped; a line repeating the previous one (rolling auto captions) is dropped."""
    out, last, t = [], '', None
    for line in str(text or '').splitlines():
        m = _T3.match(line)
        if m:
            t = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
            continue
        m = _T2.match(line)
        if m:
            t = int(m.group(1)) * 60 + int(m.group(2))
            continue
        s = re.sub(r'<[^>]+>', '', line).strip()
        if not s or t is None or s == 'WEBVTT' or s.startswith(('Kind:', 'Language:', 'NOTE')) or s == last:
            continue
        last = s
        out.append((t, s))
    return out


def compact(cues, max_chars=4000):
    """'m:ss text' lines up to max_chars."""
    lines, n = [], 0
    for t, s in cues:
        item = f'{fmt_t(t)} {s}'
        if n + len(item) + 1 > max_chars:
            break
        lines.append(item)
        n += len(item) + 1
    return lines


def match(cues, terms, pad=10.0, dur=None):
    """Cues that say one of the terms → (hits [(t, text, [terms])], merged spans [[a, b]] padded by `pad` s)."""
    pats = []
    for term in terms or []:
        term = str(term).strip().lower()
        if len(term) >= 3:
            pats.append((term, re.compile(r'(?<![a-z0-9])' + re.escape(term) + r'(?![a-z0-9])')))
    hits = []
    for t, s in cues:
        low = s.lower()
        found = [term for term, p in pats if p.search(low)]
        if found:
            hits.append((t, s, found))
    spans = []
    for t, _s, _f in hits:
        a, b = max(0.0, t - pad), t + pad
        if dur:
            b = min(float(dur), b)
        if spans and a <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], b)
        else:
            spans.append([a, b])
    return hits, spans
