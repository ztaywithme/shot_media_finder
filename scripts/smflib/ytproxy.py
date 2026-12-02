"""Proxies for yt-dlp: probed before use, rested when they fail, used in turn. After crew_v2's yt_proxy.py.

<state>/proxies.txt holds one proxy per line: socks5://user:pass@host:port, or http://user:pass@host:port. A line
without a scheme is SOCKS5. SOCKS5 lines are handed to yt-dlp as socks5h:// (names are resolved by the proxy).

* A proxy is another route for the same steps, taken only after YouTube refused the machine's own address
  (ytdlp.call), or while that address is in its cooldown.
* Before a proxy is used it is probed: a connection to it, its handshake with the name and password of the line, and
  its CONNECT to www.youtube.com:443. Nothing is sent to YouTube. The answer is kept for ytdlp.proxy.check_ttl_s.
* A proxy that fails the probe, drops the connection, or is itself refused by YouTube rests for ytdlp.proxy.rest_s;
  the next one is asked, at most ytdlp.proxy.tries per call, round-robin so that calls spread over the list.
* A machine that reaches the internet only through a proxy of its own (HTTPS_PROXY) cannot open a connection to an
  outside proxy. probe() says so, and also whether that machine proxy would carry a tunnel to it; this module never
  builds such a tunnel: yt-dlp only ever gets a proxy this machine reaches by itself.

No address, name or password of a proxy appears in any output or state file: a proxy is named by its line number
("proxy 2") and remembered by a hash of its line.
"""
from __future__ import annotations

import base64
import hashlib
import re
import socket
import struct
import time
import urllib.parse
import urllib.request

from . import common as C

DEFAULTS = {'tries': 3, 'check_timeout_s': 8, 'check_ttl_s': 600, 'rest_s': 1800, 'check_host': 'www.youtube.com',
            'probe_most': 5}
# what yt-dlp says when the proxy itself is the trouble (after crew_v2's list)
CONN_MARKS = ('socks', 'proxy', 'timed out', 'timeout', 'connection', 'network is unreachable', 'reset by peer',
              'eof occurred', 'unable to download api page')


def settings(cfg):
    y = (cfg or {}).get('ytdlp') or {}
    base = dict(DEFAULTS, tries=int(y.get('proxy_tries') or DEFAULTS['tries']))
    return C.deep_merge(base, y.get('proxy') or {})


def normal(line):
    """One line of the file → the URL yt-dlp takes. Besides scheme://user:pass@host:port the two layouts proxy
    sellers hand out are read: host:port:user:pass and user:pass:host:port (with or without a scheme)."""
    line = line.strip()
    scheme, rest = line.split('://', 1) if '://' in line else ('socks5', line)
    parts = rest.split(':')
    standard = re.fullmatch(r'[^:/@\s]+:\d{1,5}/?', rest.rpartition('@')[2]) if '@' in rest else len(parts) <= 2
    if not standard and len(parts) >= 4:
        if parts[1].isdigit():                       # host:port:user:pass (the password may hold a colon)
            host, port, user, password = parts[0], parts[1], parts[2], ':'.join(parts[3:])
        else:                                        # user:pass:host:port
            host, port, user, password = parts[-2], parts[-1], parts[0], ':'.join(parts[1:-2])
        rest = f"{urllib.parse.quote(user, safe='')}:{urllib.parse.quote(password, safe='')}@{host}:{port}"
    return ('socks5h' if scheme == 'socks5' else scheme) + '://' + rest


def lines():
    """The proxies of <state>/proxies.txt as yt-dlp takes them, in file order."""
    p = C.state_dir() / 'proxies.txt'
    if not p.exists():
        return []
    return [normal(ln) for ln in p.read_text(encoding='utf-8', errors='replace').splitlines()
            if ln.strip() and not ln.strip().startswith('#')]


def _key(p):
    return hashlib.sha1(str(p).encode('utf-8')).hexdigest()[:12]


def _state():
    return C.read_json(C.state_dir() / 'yt_proxies.json') or {}


def _save(st):
    C.write_json(C.state_dir() / 'yt_proxies.json', st)


def parse(p):
    """→ (kind 'socks' | 'http', user, password, host, port)"""
    u = urllib.parse.urlsplit(p)
    kind = 'socks' if u.scheme.startswith('socks') else 'http'
    return (kind, urllib.parse.unquote(u.username or ''), urllib.parse.unquote(u.password or ''), u.hostname,
            u.port or (1080 if kind == 'socks' else 8080))


def machine_proxy():
    """The HTTP proxy this machine's environment sends HTTPS through → (host, port, auth header | None), or None."""
    px = urllib.request.getproxies()
    raw = px.get('https') or px.get('all')
    if not raw:
        return None
    u = urllib.parse.urlsplit(raw if '://' in raw else 'http://' + raw)
    if u.scheme != 'http' or not u.hostname:
        return None
    auth = None
    if u.username:
        cred = f'{urllib.parse.unquote(u.username)}:{urllib.parse.unquote(u.password or "")}'
        auth = 'Basic ' + base64.b64encode(cred.encode()).decode()
    return u.hostname, u.port or 80, auth


def _read(sock, n):
    buf = b''
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise OSError('the connection was closed')
        buf += chunk
    return buf


def _http_connect(sock, host, port, auth=None):
    """CONNECT host:port on an HTTP proxy → the status code it answered."""
    sock.sendall((f'CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n'
                  + (f'Proxy-Authorization: {auth}\r\n' if auth else '') + '\r\n').encode('ascii'))
    head = b''
    while b'\r\n\r\n' not in head and len(head) < 16384:        # byte by byte: what follows the answer stays unread
        chunk = sock.recv(1)
        if not chunk:
            break
        head += chunk
    status = head.split(b'\r\n', 1)[0].decode('latin-1').split()
    return int(status[1]) if len(status) >= 2 and status[1].isdigit() else 0


def _socks5(sock, user, password, host, port):
    """The SOCKS5 handshake up to "connected to host:port" → None, or what stopped it: 'not_socks' (the answer is no
    SOCKS5 answer: something else sits at that address), 'auth' (name and password refused), 'connect'."""
    sock.sendall(b'\x05\x02\x00\x02' if user else b'\x05\x01\x00')
    ver, method = _read(sock, 2)
    if ver != 5:
        return 'not_socks'
    if method == 0xFF:
        return 'auth'
    if method == 2:
        u, pw = user.encode('utf-8'), password.encode('utf-8')
        sock.sendall(b'\x01' + bytes([len(u)]) + u + bytes([len(pw)]) + pw)
        if _read(sock, 2)[1] != 0:
            return 'auth'
    name = host.encode('idna')
    sock.sendall(b'\x05\x01\x00\x03' + bytes([len(name)]) + name + struct.pack('>H', int(port)))
    ver, rep, _rsv, atyp = _read(sock, 4)
    if ver != 5:
        return 'not_socks'
    if rep != 0:
        return 'connect'
    _read(sock, {1: 4, 4: 16}.get(atyp) or _read(sock, 1)[0])
    _read(sock, 2)
    return None


def reach(p, cfg=None, through_machine_proxy=False):
    """Can this proxy be used from here? A connection to it, its handshake, its CONNECT to the check host; nothing
    more is sent. → {'ok', 'stage', 'error': short words | None}. stage is None, or where it stopped:
      tcp        no connection
      tunnel     the machine proxy refused to carry it
      handshake  connected, then silence or a closed connection
      not_socks  connected, but what answers is not the proxy: a network that takes every connection itself, as the
                 sandbox of a Muse machine does (any name resolves there, any connection is accepted by its own gate)
      auth       the proxy refused the name and password
      connect    the proxy cannot reach the check host
    through_machine_proxy: the same through the machine's own HTTP proxy (a tunnel to the outside proxy first)."""
    s = settings(cfg)
    kind, user, password, host, port = parse(p)
    timeout = float(s['check_timeout_s'])
    sock = None
    stage = 'tcp'
    try:
        if through_machine_proxy:
            mp = machine_proxy()
            if not mp:
                return {'ok': False, 'stage': 'tunnel', 'error': 'this machine has no proxy of its own'}
            sock = socket.create_connection(mp[:2], timeout=timeout)
            stage = 'tunnel'
            code = _http_connect(sock, host, port, mp[2])
            if code != 200:
                return {'ok': False, 'stage': 'tunnel', 'error': f'the machine proxy answered CONNECT with {code or "nothing"}'}
        else:
            sock = socket.create_connection((host, port), timeout=timeout)
        sock.settimeout(timeout)
        stage = 'handshake'
        if kind == 'socks':
            failed = _socks5(sock, user, password, s['check_host'], 443)
        else:
            auth = ('Basic ' + base64.b64encode(f'{user}:{password}'.encode()).decode()) if user else None
            code = _http_connect(sock, s['check_host'], 443, auth)
            failed = None if code == 200 else ('auth' if code == 407 else 'connect' if code else 'not_socks')
        if failed:
            said = {'auth': 'the proxy refused the name and password',
                    'not_socks': 'what answers at that address is not the proxy: something takes the connection in its place'}
            return {'ok': False, 'stage': failed, 'error': said.get(failed) or f"the proxy could not connect to {s['check_host']}"}
        return {'ok': True, 'stage': None, 'error': None}
    except Exception as e:  # noqa: BLE001      (never the address: only what kind of failure)
        return {'ok': False, 'stage': stage, 'error': type(e).__name__}
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def rest(cfg, p, why=''):
    st = _state()
    st.setdefault('rest', {})[_key(p)] = time.time() + float(settings(cfg)['rest_s'])
    st.setdefault('why', {})[_key(p)] = str(why)[:40]
    _save(st)


def check(cfg, p, force=False):
    """The probe, remembered for check_ttl_s. A proxy that fails it rests. → bool"""
    st, now = _state(), time.time()
    hit = (st.get('checked') or {}).get(_key(p))
    if hit and not force and now - float(hit[1]) < float(settings(cfg)['check_ttl_s']):
        return bool(hit[0])
    got = reach(p, cfg)
    st = _state()
    st.setdefault('checked', {})[_key(p)] = [bool(got['ok']), time.time()]
    _save(st)
    if not got['ok']:
        rest(cfg, p, got['stage'] or 'probe')
    return bool(got['ok'])


def candidates(cfg, left=None):
    """Proxies to try for one call, one after the other: (proxy, its line number). Round-robin, resting ones skipped,
    each probed before it is handed out; at most `tries` are handed out. `left()` → seconds the call still has."""
    ps = lines()
    if not ps:
        return
    s = settings(cfg)
    st, now = _state(), time.time()
    start = int(st.get('rr') or 0) % len(ps)
    st['rr'] = (start + 1) % len(ps)
    _save(st)
    given = 0
    for p in ps[start:] + ps[:start]:
        if given >= int(s['tries']) or (left is not None and left() < float(s['check_timeout_s']) + 6):
            return
        if float((_state().get('rest') or {}).get(_key(p)) or 0) > now:
            continue
        if check(cfg, p):
            given += 1
            yield p, ps.index(p) + 1


def is_conn_error(text):
    low = str(text or '').lower()
    return any(m in low for m in CONN_MARKS)


def summary(cfg=None):
    """Counts only."""
    ps, st, now = lines(), _state(), time.time()
    resting = sum(1 for p in ps if float((st.get('rest') or {}).get(_key(p)) or 0) > now)
    return {'lines': len(ps), 'usable': len(ps) - resting, 'resting': resting}


def state_word(cfg=None):
    s = summary(cfg)
    if not s['lines']:
        return 'none'
    return f"{s['usable']} usable" + (f", {s['resting']} resting" if s['resting'] else '')


def probe(cfg):
    """For doctor.py: how do the first proxies of the file answer from this machine? Each is asked directly; when
    that fails and the machine has a proxy of its own, also through that one. → counts, one row per proxy (by line
    number, never by address), and `how`: direct | only_through_machine_proxy | unreachable | none."""
    ps = lines()
    mp = machine_proxy()
    out = {'lines': len(ps), 'machine_proxy': bool(mp), 'probed': 0, 'direct': 0, 'through_machine_proxy': 0, 'rows': []}
    if not ps:
        return dict(out, how='none')
    for n, p in enumerate(ps[:int(settings(cfg)['probe_most'])], 1):
        t0 = time.monotonic()
        direct = reach(p, cfg)
        row = {'proxy': n, 'kind': parse(p)[0], 'direct': 'ok' if direct['ok'] else f"{direct['stage']}: {direct['error']}",
               'seconds': round(time.monotonic() - t0, 1)}
        out['probed'] += 1
        st = _state()
        st.setdefault('checked', {})[_key(p)] = [bool(direct['ok']), time.time()]
        _save(st)
        if direct['ok']:
            out['direct'] += 1
            (st.get('rest') or {}).pop(_key(p), None)
            _save(st)
        else:
            rest(cfg, p, direct['stage'] or 'probe')         # yt-dlp cannot use it now: the counts say so too
            if mp and direct['stage'] in ('tcp', 'handshake', 'not_socks'):     # the proxy itself was not reached
                via = reach(p, cfg, through_machine_proxy=True)
                row['through_machine_proxy'] = 'ok' if via['ok'] else f"{via['stage']}: {via['error']}"
                out['through_machine_proxy'] += 1 if via['ok'] else 0
        out['rows'].append(row)
    out['how'] = ('direct' if out['direct'] else 'only_through_machine_proxy' if out['through_machine_proxy'] else 'unreachable')
    return out
