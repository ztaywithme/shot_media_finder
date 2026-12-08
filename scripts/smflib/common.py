"""Shared helpers: paths, config, JSON I/O, child processes and HTTP, all with hard timeouts."""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request

SKILL_DIR = pathlib.Path(__file__).resolve().parents[2]
UA = ('Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) '
      'Chrome/126.0 Safari/537.36')

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding='utf-8')
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------ paths
def _dir(env, default):
    d = pathlib.Path(os.path.expanduser(os.environ.get(env) or default))
    d.mkdir(parents=True, exist_ok=True)
    return d


def state_dir():
    """Everything that belongs to this machine: caches, shot states, secrets, the installed commit."""
    return _dir('SMF_STATE', '~/workspace/shotfinder-state')


def out_dir():
    return _dir('SMF_OUT', '~/workspace/shotfinder-out')


def cache_dir(*parts):
    d = state_dir().joinpath('cache', *parts)
    d.mkdir(parents=True, exist_ok=True)
    return d


def safe_name(s, n=80):
    return re.sub(r'[^A-Za-z0-9._-]+', '_', str(s)).strip('_')[:n] or 'x'


# ------------------------------------------------------------------ config
def deep_merge(a, b):
    out = dict(a or {})
    for k, v in (b or {}).items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


_CFG = None


def config(reload=False):
    """thresholds.yml + engines.yml (+ blocklist under 'blocklist'), then <state>/config.local.yml on top."""
    global _CFG
    if _CFG is not None and not reload:
        return _CFG
    import yaml
    cfg = {}
    for name in ('thresholds', 'engines'):
        with open(SKILL_DIR / 'config' / f'{name}.yml', encoding='utf-8') as f:
            cfg = deep_merge(cfg, yaml.safe_load(f) or {})
    with open(SKILL_DIR / 'config' / 'blocklist.yml', encoding='utf-8') as f:
        cfg['blocklist'] = yaml.safe_load(f) or {}
    local = state_dir() / 'config.local.yml'
    if local.exists():
        with open(local, encoding='utf-8') as f:
            cfg = deep_merge(cfg, yaml.safe_load(f) or {})
    measured = read_json(state_dir() / 'measured.json') or {}
    for step, sec in (measured.get('step_cost_s') or {}).items():
        if step in cfg['time']['step_cost_s'] and isinstance(sec, (int, float)) and sec > 0:
            cfg['time']['step_cost_s'][step] = round(max(5.0, float(sec) * 1.3), 1)
    _CFG = cfg
    return cfg


def searxng_env(cfg=None):
    """Environment for install/searxng_start.sh: the folder and port come from the config, the one place they are set."""
    sx = (cfg or config())['searxng']
    port = urllib.parse.urlsplit(sx['url']).port or 8888
    return dict(os.environ, SMF_SEARXNG_DIR=str(pathlib.Path(os.path.expanduser(sx['dir']))), SMF_SEARXNG_PORT=str(port))


def searxng_start(cfg=None, timeout=60):
    """Start SearXNG when it does not answer: install/searxng_start.sh, or `searxng.start_cmd` of the config.
    → what run() gives, or None when nothing was run.

    With SMF_NO_SEARXNG_START in the environment only a `start_cmd` of the config is run. The tests set it: they point
    SearXNG at a closed port, and the start script, run on a machine that has SearXNG, stops the running one first."""
    cfg = cfg or config()
    cmd = cfg['searxng'].get('start_cmd')
    if not cmd:
        if os.environ.get('SMF_NO_SEARXNG_START'):
            return None
        cmd = ['bash', str(SKILL_DIR / 'install' / 'searxng_start.sh')]
    return run(cmd, timeout, env=searxng_env(cfg))


def port_refused(url, timeout=4.0):
    """True when nothing listens at the host and port of `url` (the connection is refused): the service is not
    running, as opposed to busy or slow. (Linux refuses at once; Windows takes about two seconds to say so.)"""
    import socket
    u = urllib.parse.urlsplit(url)
    try:
        socket.create_connection((u.hostname or '127.0.0.1', u.port or (443 if u.scheme == 'https' else 80)), timeout).close()
        return False
    except ConnectionRefusedError:
        return True
    except OSError:
        return False


# ------------------------------------------------------------------ JSON
def read_json(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, obj):
    """Written aside, then renamed: a reader never sees half a file."""
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f'.tmp{os.getpid()}')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def emit(obj, code=0):
    """Every script answers with one JSON object on stdout."""
    print(json.dumps(obj, ensure_ascii=False, indent=1))
    sys.exit(code)


# ------------------------------------------------------------------ processes
def run(cmd, timeout, cwd=None, env=None):
    """Run a child with a hard timeout. The whole process group is killed when it runs over.
    → {'rc', 'out', 'err', 'timed_out', 'dur'}"""
    t0 = time.monotonic()
    kw = {'start_new_session': True} if os.name != 'nt' else {}
    try:
        p = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             encoding='utf-8', errors='replace', cwd=cwd, env=env, **kw)
    except OSError as e:
        return {'rc': 127, 'out': '', 'err': f'{type(e).__name__}: {e}', 'timed_out': False, 'dur': 0.0}
    try:
        out, err = p.communicate(timeout=max(1.0, float(timeout)))
        timed_out = False
    except subprocess.TimeoutExpired:
        try:
            if os.name != 'nt':
                os.killpg(p.pid, signal.SIGKILL)
            else:
                p.kill()
        except OSError:
            pass
        out, err = p.communicate()
        timed_out = True
    return {'rc': p.returncode, 'out': out or '', 'err': err or '', 'timed_out': timed_out,
            'dur': round(time.monotonic() - t0, 2)}


def which(name):
    return shutil.which(name)


def pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == 'nt':
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return code.value == 259
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


# ------------------------------------------------------------------ HTTP
class Crossing(Exception):
    """A redirect that leads onto Wikimedia's servers, or away from them: the request is made anew for that side."""

    def __init__(self, url):
        super().__init__(url)
        self.url = url


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Wikimedia is asked by name and other hosts are not (smflib/wikimedia.py): a redirect from one side to the other
    is not followed with the headers of the side it came from."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        from . import wikimedia
        if wikimedia.ours(newurl) != wikimedia.ours(req.full_url):
            try:
                fp.close()
            except Exception:  # noqa: BLE001
                pass
            raise Crossing(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_WIRE_SAFE = "%/:=&?~#+!$,;'@()*[]"       # what an address may hold as it is; '%' so that an escape is not escaped again


def wire_url(url):
    """An address as it can be sent: characters outside ASCII and blanks are percent-encoded (UTF-8), a host name
    with such characters is written in its IDNA form. An address that is plain already comes back as it is.
    Search engines hand out addresses as people wrote them (a shop page named in Cyrillic or Japanese, a file name
    with a blank): http.client refuses them, in the request line and in a header (UnicodeEncodeError, InvalidURL).
    In a real shot a thumbnail was lost because the address of its page, sent as `Referer`, was such a one."""
    url = str(url or '').strip()
    if url.isascii() and not any(ch.isspace() for ch in url):
        return url

    def enc(part):
        return urllib.parse.quote(part, safe=_WIRE_SAFE)
    try:
        p = urllib.parse.urlsplit(url)
        netloc = p.netloc
        if p.hostname and not netloc.isascii():
            who = (p.username or '') + (':' + p.password if p.password else '')
            netloc = ((enc(who) + '@') if who else '') + p.hostname.encode('idna').decode('ascii') \
                + (f':{p.port}' if p.port else '')
        return urllib.parse.urlunsplit((p.scheme, netloc, enc(p.path), enc(p.query), enc(p.fragment)))
    except (ValueError, UnicodeError):
        return enc(url)


def wire_headers(headers):
    """Header values as they can be sent (http.client writes them in Latin-1): the address in `Referer` as wire_url
    writes it, any other value without the characters that cannot be sent."""
    out = {}
    for name, value in (headers or {}).items():
        value = str(value)
        if name.lower() == 'referer':
            value = wire_url(value)
        elif not value.isascii():
            value = value.encode('latin-1', 'ignore').decode('latin-1')
        out[name] = value
    return out


def fetch(url, timeout, max_bytes, headers):
    """One GET with exactly these headers → (bytes, final_url, content_type). An answer sent gzip-compressed is
    unpacked; neither form is read beyond max_bytes. The address and the header values go out in their wire form
    (wire_url, wire_headers)."""
    req = urllib.request.Request(wire_url(url), headers=wire_headers(headers))
    with urllib.request.build_opener(_Redirects).open(req, timeout=max(1.0, float(timeout))) as r:
        data = r.read(max_bytes + 1)
        if len(data) <= max_bytes and (r.headers.get('Content-Encoding') or '').lower() == 'gzip':
            import zlib
            data = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(data, max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError(f'response larger than {max_bytes} bytes')
        return data, r.geturl(), (r.headers.get('Content-Type') or '').lower()


def http_get(url, timeout=15, max_bytes=5_000_000, headers=None, patience=0.0):
    """→ (bytes, final_url, content_type). Raises on any error; never reads more than max_bytes.
    An address on Wikimedia's servers is asked the way its robot policy wants (smflib/wikimedia.py: by name, two at a
    time on the whole machine, in a size it renders); wikimedia.Refused is raised when it is not to be asked now.
    `patience`: the seconds this call may wait out a pause Wikimedia asked for, on top of `timeout`."""
    from . import wikimedia
    for _ in range(4):
        try:
            if wikimedia.ours(url):
                return wikimedia.get(url, timeout, max_bytes, headers, patience)
            h = {'User-Agent': UA, 'Accept': '*/*'}
            h.update(headers or {})
            return fetch(url, timeout, max_bytes, h)
        except Crossing as e:
            url = e.url
    raise ValueError('redirected to and fro between Wikimedia and other hosts')


def tail(text, n=300):
    text = (text or '').strip()
    return text[-n:]


def scrub(text):
    """Proxy credentials and API keys never leave the machine."""
    text = re.sub(r'://[^/@\s:]+:[^/@\s]+@', '://***@', text or '')
    return re.sub(r'(api_key=)[^&\s"\'<>]+', r'\1***', text)
