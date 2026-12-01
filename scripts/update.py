#!/usr/bin/env python3
"""update.py: keep the installed skill in step with its GitHub branch, without ever breaking the running copy.

  update.py check     fetch, compare the installed commit with the branch, list what changed (changes nothing)
  update.py apply     take the new version into a temp folder, run its offline tests there, then sync the installed
                      folder file by file, re-run only the setup a changed file needs, smoke-test, record the commit.
                      A failed test or smoke check leaves (or restores) the old version.
  update.py status    installed commit and paths

Three places: the git clone (repo), the installed skill folder (install), and the state folder that holds
`installed_commit` and a manifest of the installed files. Files edited in place (for example SKILL.md) are saved under
<state>/local_edits/ before the repository version replaces them. skill.yaml keeps a `skill_improvement:` block that
Muse added. Writes happen under the folder's `.write-lock`. Never runs while a shot is being worked on.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import io
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from smflib import common as C          # noqa: E402
from smflib import shotstate as SS      # noqa: E402

SKIP_NAMES = {'.write-lock', '__pycache__', '.git', '.pytest_cache'}
ENGINE_FILES = ('config/engines.yml', 'install/apply_engines.py')


def settings(args):
    st = C.read_json(C.state_dir() / 'update.json') or {}
    conf = {
        'repo': args.repo or os.environ.get('SMF_REPO') or st.get('repo') or '~/workspace/shotfinder-repo',
        'install': args.install or os.environ.get('SMF_INSTALL') or st.get('install') or '~/workspace/custom-skills/shot_media_finder',
        'branch': args.branch or os.environ.get('SMF_BRANCH') or st.get('branch') or 'main',
        'skill_path': args.skill_path or st.get('skill_path') or '.',
    }
    conf['repo'] = str(pathlib.Path(os.path.expanduser(conf['repo'])))
    conf['install'] = str(pathlib.Path(os.path.expanduser(conf['install'])))
    return conf


def git(repo, *a, timeout=90):
    return C.run(['git', '-C', repo] + list(a), timeout)


def installed_commit():
    try:
        return (C.state_dir() / 'installed_commit').read_text(encoding='utf-8').strip() or None
    except OSError:
        return None


def target_commit(conf, fetch=True):
    """→ (sha, error). The branch tip on origin after a fetch; the local branch when there is no remote."""
    if fetch:
        r = git(conf['repo'], 'fetch', '--quiet', 'origin', conf['branch'], timeout=120)
        if r['rc'] != 0:
            return None, 'git fetch failed: ' + C.tail(r['err'], 200)
    for ref in (f"origin/{conf['branch']}", conf['branch'], 'HEAD'):
        r = git(conf['repo'], 'rev-parse', '--verify', '--quiet', ref + '^{commit}')
        if r['rc'] == 0 and r['out'].strip():
            return r['out'].strip(), None
    return None, 'no commit found for the branch'


def export(conf, sha, dest):
    """The skill folder as committed at `sha` → path inside dest."""
    cmd = ['git', '-C', conf['repo'], 'archive', '--format=tar', sha]
    if conf['skill_path'] not in ('.', ''):
        cmd.append(conf['skill_path'])
    p = subprocess.run(cmd, capture_output=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError('git archive failed: ' + p.stderr.decode('utf-8', 'replace')[-200:])
    with tarfile.open(fileobj=io.BytesIO(p.stdout)) as tar:
        tar.extractall(dest, filter='data')
    root = pathlib.Path(dest)
    return root if conf['skill_path'] in ('.', '') else root / conf['skill_path']


def manifest(folder):
    """{relative path: sha256} of every file that belongs to the skill."""
    folder = pathlib.Path(folder)
    out = {}
    if not folder.exists():
        return out
    for p in sorted(folder.rglob('*')):
        if not p.is_file() or SKIP_NAMES & set(p.relative_to(folder).parts) or p.suffix == '.pyc':
            continue
        out[p.relative_to(folder).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def keep_block(installed_text, new_text, key='skill_improvement'):
    """A top-level YAML block Muse added to the installed file survives the update."""
    if re.search(rf'^{key}:', new_text, re.M):
        return new_text
    block, take = [], False
    for ln in installed_text.splitlines():
        if re.match(rf'^{key}:', ln):
            take = True
            block.append(ln)
        elif take:
            if ln.strip() and not ln[0].isspace():
                break
            block.append(ln)
    while block and not block[-1].strip():
        block.pop()
    return new_text.rstrip('\n') + '\n' + '\n'.join(block) + '\n' if block else new_text


class WriteLock:
    """flock on <install>/.write-lock, the lock Muse's own writers use. No-op where fcntl does not exist."""

    def __init__(self, install, wait_s=30):
        self.path, self.wait_s, self.f = pathlib.Path(install) / '.write-lock', wait_s, None

    def __enter__(self):
        try:
            import fcntl
        except ImportError:
            return self
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, 'a')
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        t_end = time.monotonic() + self.wait_s
        while True:
            try:
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.monotonic() > t_end:
                    self.f.close()
                    self.f = None
                    raise RuntimeError('the skill folder is locked by another writer')
                time.sleep(0.5)

    def __exit__(self, *exc):
        if self.f:
            self.f.close()
        return False


def sync(src, install, old_manifest, new_manifest):
    """Make install hold exactly the files of src (plus whatever was never part of the skill). → (written, removed)"""
    src, install = pathlib.Path(src), pathlib.Path(install)
    install.mkdir(parents=True, exist_ok=True)
    written, removed = [], []
    for rel, sha in new_manifest.items():
        dst = install / rel
        data = (src / rel).read_bytes()
        if rel == 'skill.yaml' and dst.exists():
            data = keep_block(dst.read_text(encoding='utf-8', errors='replace'), data.decode('utf-8')).encode('utf-8')
        if dst.exists() and dst.read_bytes() == data:
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + '.smf-tmp')
        tmp.write_bytes(data)
        os.replace(tmp, dst)
        written.append(rel)
    for rel in old_manifest:
        if rel not in new_manifest and (install / rel).exists():
            (install / rel).unlink()
            removed.append(rel)
    return written, removed


def local_edits(install, old_manifest):
    """Files of the skill that were changed on this machine since the last install."""
    install = pathlib.Path(install)
    out = []
    for rel, sha in old_manifest.items():
        p = install / rel
        if not p.exists():
            continue
        raw = p.read_bytes()
        if hashlib.sha256(raw).hexdigest() == sha:
            continue
        if rel == 'skill.yaml':          # a skill_improvement block added by Muse is expected, not an edit to report
            m = re.search(rb'^skill_improvement:', raw, re.M)
            if m and hashlib.sha256(raw[:m.start()]).hexdigest() == sha:
                continue
        out.append(rel)
    return sorted(out)


def classify(changed):
    return {'requirements': 'requirements.txt' in changed,
            'engines': any(f in changed for f in ENGINE_FILES),
            'searxng_patch': 'install/patch_ddg.py' in changed}


# ------------------------------------------------------------------ commands
def cmd_status(args):
    conf = settings(args)
    C.emit({'ok': True, 'installed_commit': installed_commit(), **conf, 'state': str(C.state_dir())})


def cmd_check(args):
    conf = settings(args)
    tgt, err = target_commit(conf, fetch=not args.no_fetch)
    if not tgt:
        C.emit({'ok': False, 'error': 'no_target_commit', 'detail': err, **conf}, 1)
    inst = installed_commit()
    old = C.read_json(C.state_dir() / 'installed_manifest.json') or {}
    out = {'ok': True, 'installed_commit': inst, 'target_commit': tgt, 'local_edits': local_edits(conf['install'], old)}
    if inst and git(conf['repo'], 'cat-file', '-e', inst + '^{commit}')['rc'] == 0:
        path = [] if conf['skill_path'] in ('.', '') else ['--', conf['skill_path']]
        r = git(conf['repo'], 'diff', '--name-status', inst, tgt, *path)
        rows = [ln.split('\t') for ln in r['out'].splitlines() if ln.strip()]
        out['changed'] = [{'status': x[0], 'file': x[-1]} for x in rows]
        out['needs'] = classify({x[-1] for x in rows})
    else:
        with tempfile.TemporaryDirectory(dir=C.state_dir()) as tmp:
            new = manifest(export(conf, tgt, tmp))
        have = manifest(conf['install'])
        out['installed_commit_unknown'] = True
        out['differs_from_target'] = sorted(f for f in set(new) | set(have) if new.get(f) != have.get(f))
        out['hint'] = ('No recorded commit. The list shows which installed files differ from the branch tip; '
                       'apply will bring the folder to that commit and record it.')
    out['up_to_date'] = inst == tgt and not out['local_edits']
    C.emit(out)


def run_step(name, cmd, timeout, env=None, cwd=None):
    r = C.run(cmd, timeout, env=env, cwd=cwd)
    return {'step': name, 'ok': r['rc'] == 0 and not r['timed_out'], 'seconds': r['dur'],
            'tail': C.scrub(C.tail(r['out'] if r['rc'] == 0 else (r['err'] or r['out']), 400))}


def cmd_apply(args):
    conf = settings(args)
    busy = SS.active_is_fresh()
    if busy and not args.force:
        C.emit({'ok': False, 'error': 'shot_in_progress', 'shot_id': busy.get('shot_id'),
                'hint': 'A shot is being worked on. Apply the update after shot.py finish.'}, SS.EXIT_BUSY)
    tgt, err = target_commit(conf, fetch=not args.no_fetch)
    if not tgt:
        C.emit({'ok': False, 'error': 'no_target_commit', 'detail': err, **conf}, 1)
    inst = installed_commit()
    old = C.read_json(C.state_dir() / 'installed_manifest.json') or {}
    edits = local_edits(conf['install'], old)
    if inst == tgt and not edits and not args.force:
        C.emit({'ok': True, 'up_to_date': True, 'installed_commit': inst})
    steps, install = [], pathlib.Path(conf['install'])
    tmp = tempfile.mkdtemp(prefix='update-', dir=C.state_dir())
    try:
        src = export(conf, tgt, tmp)
        new = manifest(src)
        if 'SKILL.md' not in new or 'skill.yaml' not in new:
            C.emit({'ok': False, 'error': 'not_a_skill', 'detail': 'the commit has no SKILL.md / skill.yaml at the skill path'}, 1)
        # 1. offline tests of the NEW version, in an empty state folder, before anything is replaced
        if not args.skip_tests:
            env = dict(os.environ, SMF_STATE=str(pathlib.Path(tmp) / '_state'), SMF_OUT=str(pathlib.Path(tmp) / '_out'))
            t = run_step('offline tests', [sys.executable, str(src / 'tests' / 'selftest.py')], 600, env=env)
            steps.append(t)
            if not t['ok']:
                C.emit({'ok': False, 'error': 'tests_failed', 'target_commit': tgt, 'steps': steps,
                        'hint': 'Nothing was changed; the installed version keeps running.'}, 1)
        changed = {f for f in set(new) | set(old) if new.get(f) != old.get(f)}
        prev = C.state_dir() / 'prev'
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        with WriteLock(install):
            shutil.rmtree(prev, ignore_errors=True)
            if install.exists():
                shutil.copytree(install, prev, ignore=shutil.ignore_patterns('.write-lock', '__pycache__'))
            saved = []
            for rel in edits:
                keep = C.state_dir() / 'local_edits' / f"{rel.replace('/', '__')}.{stamp}"
                keep.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(install / rel, keep)
                saved.append(str(keep))
            written, removed = sync(src, install, old, new)
            for sh in list(install.glob('install/*.sh')) + [install / 'run']:
                try:
                    os.chmod(sh, 0o755)
                except OSError:
                    pass
        # 2. only the setup that a changed file needs
        failed = None
        if not args.no_post:
            needs = classify(changed)
            if needs['requirements']:
                steps.append(run_step('pip install', [sys.executable, '-m', 'pip', 'install', '-q', '-r',
                                                     str(install / 'requirements.txt')], 900))
            if needs['searxng_patch']:
                src_dir = pathlib.Path(os.path.expanduser(C.config()['searxng']['dir'])) / 'searxng-src'
                steps.append(run_step('DuckDuckGo patch', [sys.executable, str(install / 'install' / 'patch_ddg.py'), str(src_dir)], 30))
                steps[-1]['ok'] = True          # exit 2 = upstream changed: reported, not a reason to roll back
            if needs['engines'] or needs['searxng_patch']:
                steps.append(run_step('apply engines', [sys.executable, str(install / 'install' / 'apply_engines.py')], 180))
            steps.append(run_step('smoke test', [sys.executable, str(install / 'scripts' / 'doctor.py'), 'preflight'], 120))
            failed = next((x['step'] for x in steps if not x['ok']), None)
        first_install = inst is None and not old
        if failed and not first_install:
            with WriteLock(install):
                back = manifest(prev)
                sync(prev, install, new, back)
            C.emit({'ok': False, 'error': 'post_step_failed', 'failed_step': failed, 'steps': steps, 'rolled_back': True,
                    'installed_commit': inst, 'target_commit': tgt}, 1)
        (C.state_dir() / 'installed_commit').write_text(tgt + '\n', encoding='utf-8')
        C.write_json(C.state_dir() / 'installed_manifest.json', new)
        C.write_json(C.state_dir() / 'update.json', conf)
        if failed:      # a first install has no older version to go back to: the files stay, the problem is reported
            C.emit({'ok': False, 'error': 'first_install_incomplete', 'failed_step': failed, 'steps': steps,
                    'installed_commit': tgt, 'hint': 'Fix what the failed step reports, then run doctor.py full.'}, 1)
        C.emit({'ok': True, 'updated': True, 'from_commit': inst, 'installed_commit': tgt, 'files_written': written,
                'files_removed': removed, 'local_edits_saved': saved or None, 'steps': steps,
                'note': 'A changed SKILL.md is read by Muse from the next session on.' if 'SKILL.md' in written else None})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('cmd', choices=['check', 'apply', 'status'])
    ap.add_argument('--repo')
    ap.add_argument('--install')
    ap.add_argument('--branch')
    ap.add_argument('--skill-path')
    ap.add_argument('--no-fetch', action='store_true', help='use the clone as it is (no network)')
    ap.add_argument('--skip-tests', action='store_true')
    ap.add_argument('--no-post', action='store_true', help='sync files only: no pip, no engine setup, no smoke test')
    ap.add_argument('--force', action='store_true')
    args = ap.parse_args()
    {'check': cmd_check, 'apply': cmd_apply, 'status': cmd_status}[args.cmd](args)


if __name__ == '__main__':
    main()
