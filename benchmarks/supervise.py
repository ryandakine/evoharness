#!/usr/bin/env python3
"""Run one benchmark phase in a transient user service with ExecStopPost recovery."""
from __future__ import annotations

import argparse
import configparser
import fcntl
import json
import math
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import ExitStack, suppress
from functools import partial
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

UNIT = 'evoharness-bench.service'
RESTORED = 'voice-typer-tray-restored.service'
OWNERS = ('voice-typer.service', 'voice-to-text.service')
COLIBRI = 'colibri-hermes.service'
# One lock for the rig's graphics card, shared with ~/bin/gpu-lease and colibri-hermes.service.
GPU_LEASE = 'gpu-lease.lock'
OFF = ('inactive', 'failed')
TRAY = 'voice_typer_tray.py'
CHILD = 'voice_typer_whisper.py'
DISPLAY_ENV = ('DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'XDG_RUNTIME_DIR', 'XDG_SESSION_TYPE',
               'WAYLAND_DISPLAY', 'HOME', 'USER', 'PATH', 'LANG', 'XDG_CURRENT_DESKTOP', 'PULSE_SERVER')
LOADED = re.compile(r'faster-whisper loaded.*?\bmodel=([^\s,)]+).*?\bdevice=([^\s,)]+)')
SCRIPT = Path(__file__).resolve()


class System:
    env = os.environ
    now = staticmethod(time.monotonic)
    sleep = staticmethod(time.sleep)
    handle = staticmethod(signal.signal)

    @property
    def pid(self):
        return os.getpid()

    def command(self, *cmd, check=True, timeout=5):
        try:
            return subprocess.run(cmd, check=check, capture_output=True, text=True, timeout=timeout,
                                  start_new_session=True).stdout
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            stderr = exc.stderr or ''
            if isinstance(stderr, bytes):
                stderr = stderr.decode(errors='replace')
            raise OSError(f'{cmd[0]} failed or timed out: {stderr[:300]}') from exc

    def execute(self, argv, env):
        os.execve(argv[0], argv, env)

    def processes(self):
        for path in Path('/proc').iterdir():
            if path.name.isdecimal():
                try:
                    if path.stat().st_uid == os.getuid():
                        yield int(path.name), self._fields(path / 'cmdline')
                except (FileNotFoundError, ProcessLookupError):
                    continue

    def _fields(self, path):
        return [os.fsdecode(x) for x in path.read_bytes().split(b'\0') if x]

    def cgroup(self, pid):
        return Path(f'/proc/{pid}/cgroup').read_text().strip()

    def cwd(self, pid):
        return os.readlink(f'/proc/{pid}/cwd')

    def environ(self, pid):
        return dict(s.split('=', 1) for s in self._fields(Path(f'/proc/{pid}/environ')) if '=' in s)

    def send(self, pid, sig):
        try:
            fd = os.pidfd_open(pid)
            try:
                if pid != self.pid and scripts(self._fields(Path(f'/proc/{pid}/cmdline'))):
                    signal.pidfd_send_signal(fd, sig)
            finally:
                os.close(fd)
        except (FileNotFoundError, ProcessLookupError):
            pass

    def http(self, path, payload=None, *, timeout):
        data = None if payload is None else json.dumps(payload).encode()
        req = Request('http://127.0.0.1:11434' + path, data, {'Content-Type': 'application/json'})
        with build_opener(ProxyHandler({})).open(req, timeout=timeout) as response:
            return json.load(response)


def state_path(system):
    return Path(system.env['XDG_RUNTIME_DIR']) / 'evoharness-bench/state.json'


def log_path(system):
    return Path(system.env['HOME']) / 'voice-to-text-system/voice_typer.log'


def write(path, state, *, locks=None):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', delete=False) as f:
        json.dump(state, f)
        f.flush()
        if locks is not None:
            # Keep both inodes locked across replacement until the terminal status is visible.
            replacement = locks.enter_context(open(f.name))
            fcntl.flock(replacement, fcntl.LOCK_EX)
        os.replace(f.name, path)


def scripts(argv):
    if len(argv) < 2 or not os.path.basename(argv[0]).startswith('python'):
        return set()
    return {os.path.basename(argv[1])} & {TRAY, CHILD}


def voice(system):
    trays, children = [], []
    for pid, argv in system.processes():
        if pid == system.pid:
            continue
        names = scripts(argv)
        if TRAY in names:
            trays.append(pid)
        elif CHILD in names:
            children.append(pid)
    return trays, children


def control(system, action, unit, **kw):
    return system.command('systemctl', '--user', action, unit, **kw)


def properties(system, unit, *keys):
    output = system.command('systemctl', '--user', 'show', unit, '--property=' + ','.join(keys),
                            check='LoadState' not in keys)
    return dict(line.split('=', 1) for line in output.splitlines() if '=' in line)


def colibri(system):
    return properties(system, COLIBRI, 'ActiveState')['ActiveState']


def hold_gpu(system):
    """Take the rig's shared GPU lock for the whole run, or refuse if another job has the card.

    The flock(2) sits on an inheritable descriptor, so it survives execve into run.py and the
    kernel releases it when the run exits or dies. The file's text names the holder."""
    path = Path(system.env['XDG_RUNTIME_DIR']) / GPU_LEASE
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        holder = path.read_text(errors='replace').strip() or 'unknown holder'
        raise OSError(f'GPU busy: {holder}') from None
    os.set_inheritable(fd, True)
    os.ftruncate(fd, 0)
    os.write(fd, f'evoharness-bench pid={system.pid} since={time.strftime("%Y-%m-%dT%H:%M:%S%z")}\n'.encode())


def desktop(path):
    config = configparser.ConfigParser(interpolation=None, strict=False)
    config.read(path)
    entry = config['Desktop Entry']
    command = [a for a in shlex.split(entry['Exec']) if not re.fullmatch('%[a-zA-Z]', a)]
    if not command:
        raise ValueError('empty tray Exec')
    return command, entry.get('Path')


def snapshot(system, run_id):
    trays, children = voice(system)
    v = dict(tray=bool(trays), whisper=bool(children))
    if trays:
        if len(trays) != 1:
            raise ValueError('multiple voice trays')
        pid = trays[0]
        group = system.cgroup(pid).split('/')[-1]
        owner = group if group in (*OWNERS, RESTORED) else 'session'
        command, cwd = desktop(Path(system.env['HOME']) / '.config/autostart/voice-typer-tray.desktop')
        with log_path(system).open('rb') as f:
            info = os.fstat(f.fileno())
            loaded = LOADED.findall(f.read(info.st_size).decode(errors='replace'))
        if not loaded:
            raise ValueError('unknown voice model')
        v.update(pid=pid, owner=owner, command=command, cwd=cwd or system.cwd(pid),
                 env={k: val for k, val in system.environ(pid).items() if k in DISPLAY_ENV},
                 inode=info.st_ino, size=info.st_size, model=loaded[-1][0], device=loaded[-1][1])
    return dict(run_id=run_id, INVOCATION_ID=system.env['INVOCATION_ID'], time=time.time(),
                status='recorded', voice=v, colibri=colibri(system), warnings=[])


def wait(system, deadline, predicate):
    while not predicate():
        remaining = deadline - system.now()
        if remaining <= 0:
            return False
        system.sleep(min(1, remaining))
    return True


def stop_children(system, deadline):
    for pid in voice(system)[1]:
        system.send(pid, signal.SIGTERM)
    if not wait(system, min(deadline, system.now() + 5), lambda: not voice(system)[1]):
        for pid in voice(system)[1]:
            system.send(pid, signal.SIGKILL)


def stop(system, run_id):
    state = snapshot(system, run_id)
    path = state_path(system)
    write(path, state)
    deadline = system.now() + 60
    v = state['voice']
    if v['tray']:
        if v['owner'] == 'session':
            if v['pid'] in voice(system)[0]:
                system.send(v['pid'], signal.SIGTERM)
        else:
            control(system, 'stop', v['owner'], timeout=30)
        if not wait(system, deadline, lambda: not voice(system)[0]):
            return 1
    stop_children(system, deadline)
    if state['colibri'] not in OFF:
        control(system, 'stop', COLIBRI, timeout=max(1, min(30, deadline - system.now())))
    if not wait(system, deadline, lambda: not any(voice(system)) and colibri(system) in OFF):
        return 1
    state['status'] = 'stopped-verified'
    write(path, state)
    return 0


def unload(system, warnings):
    deadline = system.now() + 60

    def request(path, payload=None):
        left = deadline - system.now()
        if left <= 0:
            raise TimeoutError
        return system.http(path, payload, timeout=min(5, left))

    try:
        models = request('/api/ps')['models']
        for model in models:
            try:
                request('/api/generate', dict(model=model['name'], keep_alive=0))
            except Exception as exc:
                warnings.append(f'Ollama model unload: {type(exc).__name__}')
        if models and not wait(system, deadline, lambda: not request('/api/ps')['models']):
            raise TimeoutError
    except Exception as exc:
        warnings.append(f'Ollama unload: {type(exc).__name__}')


def launch(system, v, retry):
    owner = v['owner']
    if owner in OWNERS and not retry:
        control(system, 'start', owner, timeout=20)
        return
    unit = owner if owner in OWNERS else RESTORED
    for action, timeout in (('stop', 30), ('reset-failed', 10)):
        with suppress(OSError):
            control(system, action, unit, check=False, timeout=timeout)
    if owner in OWNERS:
        control(system, 'start', owner, timeout=20)
    else:
        system.command('systemd-run', '--user', '--collect', '--unit=' + unit.removesuffix('.service'),
                       '--expand-environment=no', '-p', 'TimeoutStopSec=15', '--working-directory=' + v['cwd'],
                       *(f'--setenv={k}={val}' for k, val in v['env'].items()), '--', *v['command'], timeout=20)


def ready(system, v, inode, offset):
    try:
        with log_path(system).open('rb') as f:
            info = os.fstat(f.fileno())
            if info.st_ino == inode and info.st_size >= offset:
                f.seek(offset)
            lines = f.read().decode(errors='replace').splitlines()
    except FileNotFoundError:
        return False
    stage = 0
    for line in lines:
        match = LOADED.search(line)
        if match:
            if match.groups() != (v['model'], 'cuda'):
                raise ValueError('degraded voice model or device')
            stage = 1
        elif stage == 1 and 'Ready.' in line:
            stage = 2
        elif stage == 2 and 'Microphone stream started' in line:
            stage = 3
    return stage == 3 and all(voice(system))


def restore_voice(system, v, warnings):
    unload(system, warnings)
    inode, offset = v['inode'], v['size']
    for retry in (False, True):
        if retry:
            try:
                info = log_path(system).stat()
                inode, offset = info.st_ino, info.st_size
            except FileNotFoundError:
                inode, offset = 0, 0
        try:
            trays, children = voice(system)
            if children and not trays:
                deadline = system.now() + 10
                stop_children(system, deadline)
                if not wait(system, deadline, lambda: not voice(system)[1]):
                    raise OSError('orphan Whisper child still running')
            launch(system, v, retry)
            if wait(system, system.now() + 90, partial(ready, system, v, inode, offset)):
                return True
        except OSError as exc:
            warnings.append(f'voice start: {exc}')
    return False


def recover(system, state):
    v = state['voice']
    warnings = state['warnings']
    success = True
    if v['tray']:
        try:
            trays, children = voice(system)
            if trays:
                # Never create a second tray after a partial stop or a new login.
                if not state['stop_verified'] and v['pid'] in trays:
                    warnings.append('Tray survived a failed stop. Please check dictation.')
                    success = bool(children)
                else:
                    success = wait(system, system.now() + 90, partial(ready, system, v, v['inode'], v['size']))
            else:
                success = restore_voice(system, v, warnings)
        except Exception as exc:
            warnings.append(f'voice: {exc}')
            success = False
    elif v['whisper']:
        state['orphan_skipped'] = True
    if state['colibri'] not in OFF:
        try:
            control(system, 'start', COLIBRI, timeout=120)
            if not wait(system, system.now() + 10, lambda: colibri(system) == 'active'):
                success = False
        except Exception as exc:
            warnings.append(f'Colibri: {exc}')
            success = False
    return success


def marker_path(system):
    return Path(system.env['HOME']) / '.local/state/evoharness-bench/last-restore-failed.json'


def report_failure(system, state):
    try:
        write(marker_path(system), state)
    except OSError:
        state.setdefault('warnings', []).append('cannot update persistent restore marker')
    with suppress(OSError):
        system.command('notify-send', '-u', 'critical', 'Benchmark service restore failed',
                       'Check voice typing and Colibri.')


def restore(system, run_id):
    path = state_path(system)
    try:
        lock = path.open()
    except FileNotFoundError:
        return 0
    with lock, ExitStack() as locks:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = json.loads(path.read_bytes())
        if state['run_id'] != run_id or state['status'] == 'restored-verified':
            return 0
        if state['status'] in ('restoring', 'restore-failed'):
            return 1
        state.update(stop_verified=state['status'] == 'stopped-verified', status='restoring',
                     **{k: system.env.get(k) for k in ('SERVICE_RESULT', 'EXIT_CODE', 'EXIT_STATUS')})
        try:
            state['before_restore'] = dict(voice=any(voice(system)), colibri=colibri(system))
        except Exception as exc:
            state['warnings'].append(f'service check: {exc}')
            state['before_restore'] = dict(voice=None, colibri='unknown')
        try:
            write(path, state, locks=locks)
        except OSError:
            state['warnings'].append('cannot persist restoring status')
        success = recover(system, state)
        state['status'] = 'restored-verified' if success else 'restore-failed'
        if success:
            try:
                marker_path(system).unlink(missing_ok=True)
            except OSError:
                state['warnings'].append('cannot update persistent restore marker')
        else:
            report_failure(system, state)
        write(path, state)
        return 0 if success else 1


def transient_command(unit, hours, pre, post, main):
    cmd = ['systemd-run', '--user', '--collect', '--no-block', '--unit=' + unit.removesuffix('.service'),
           '--expand-environment=no', '--working-directory=' + str(Path.cwd()),
           '-p', 'Type=exec', '-p', 'TimeoutStartSec=120', '-p', 'TimeoutStopSec=330']
    if hours is not None:
        seconds = hours * 3600
        if not math.isfinite(seconds) or seconds < 1:
            raise ValueError('invalid --max-hours')
        cmd.extend(['-p', f'RuntimeMaxSec={int(seconds)}'])
    return [*cmd, '-p', 'ExecStartPre=' + shlex.join(pre), '-p', 'ExecStopPost=' + shlex.join(post),
            '--', *main]


def unit_command(run_id, hours, args):
    script = [sys.executable, str(SCRIPT)]
    return transient_command(UNIT, hours, [*script, '_stop', '--run-id', run_id],
                             [*script, '_restore', '--run-id', run_id],
                             [*script, '_exec', '--run-id', run_id, '--', *args])


def result(state, run_id, signum):
    current = state.get('run_id') == run_id
    if current and state['status'] != 'restored-verified':
        v = state.get('voice', {})
        if state['status'] == 'recorded' and state.get('colibri') in OFF and not (v.get('tray') or v.get('whisper')):
            return 128 + signum if signum else 69
        return 70
    if signum:
        return 128 + signum
    if not current or not state['stop_verified']:
        return 69
    if state['SERVICE_RESULT'] == 'timeout':
        return 124
    status = state.get('EXIT_STATUS')
    kind = state.get('EXIT_CODE')
    if kind in ('killed', 'dumped'):
        sig = signal.Signals.__members__.get('SIG' + str(status))
        return 128 + sig if sig else 70
    if kind != 'exited' or not re.fullmatch('[0-9]{1,3}', str(status)):
        return 70
    code = int(status)
    before = state['before_restore']
    return code or (73 if before['voice'] or before['colibri'] not in OFF else 0)


def foreground(system, run_id, cmd):
    signum = 0
    sent = False

    def latch(sig, frame):
        nonlocal signum
        if not signum:
            signum = sig

    handlers = {s: system.handle(s, latch) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        try:
            system.command(*cmd)
        except OSError as exc:
            print(f'Launch refused: {exc}', file=sys.stderr)
            return 64
        while True:
            if signum and not sent:
                sent = True
                try:
                    control(system, 'stop', UNIT, check=False, timeout=340)
                except OSError:
                    pass
            load = properties(system, UNIT, 'LoadState').get('LoadState')
            if load == 'not-found':
                break
            if not load:
                raise OSError('user manager unavailable')
            system.sleep(1)
        try:
            state = json.loads(state_path(system).read_bytes())
        except FileNotFoundError:
            state = {}
        code = result(state, run_id, signum)
    except (OSError, KeyError, ValueError) as exc:
        print(f'Cannot verify restoration: {exc}', file=sys.stderr)
        state = dict(run_id=run_id, status='unverified')
        code = 70
    finally:
        for sig, handler in handlers.items():
            system.handle(sig, handler)
    if code == 70:
        with suppress(OSError, ValueError):
            marker = json.loads(marker_path(system).read_bytes())
            if isinstance(marker, dict) and marker.get('run_id') == run_id:
                return code
        report_failure(system, state)
    return code


def main(argv=None, *, system=None):
    system = system or System()
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = p.add_subparsers(dest='action', required=True)
    for name in ('run', '_stop', '_exec', '_restore'):
        parser = sub.add_parser(name, allow_abbrev=False)
        if name == 'run':
            parser.add_argument('--max-hours', type=float)
            parser.add_argument('--dry-run', action='store_true')
        else:
            parser.add_argument('--run-id', required=True)
        if name in ('run', '_exec'):
            parser.add_argument('runner', nargs=argparse.REMAINDER)
    try:
        args = p.parse_args(argv)
        if args.action == '_stop':
            return stop(system, args.run_id)
        if args.action == '_restore':
            return restore(system, args.run_id)
        if args.runner[:1] != ['--']:
            p.error('expected -- before runner arguments')
        runner = args.runner[1:]
        if args.action == '_exec':
            env = {k: system.env[k] for k in ('HOME', 'INVOCATION_ID', 'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS')}
            env['PATH'] = '/usr/local/bin:/usr/bin:/bin'
            hold_gpu(system)
            return system.execute([sys.executable, str(SCRIPT.with_name('run.py')), *runner], env)
        if __package__:
            from .run import runner_args
        else:
            from run import runner_args
        options = runner_args(runner)
        if options.split == 'test':
            if args.max_hours is None:
                p.error('--split test requires --max-hours')
            if not re.fullmatch('[0-9a-f]{64}', options.owner_approved_decision or ''):
                p.error('--split test requires --owner-approved-decision SHA256')
        run_id = uuid.uuid4().hex
        cmd = unit_command(run_id, args.max_hours, runner)
        if args.dry_run:
            trays, children = voice(system)
            print(f'Tray: {trays}, Whisper: {children}, Colibri: {colibri(system)}')
            print(shlex.join(cmd))
            return 0
        return foreground(system, run_id, cmd)
    except SystemExit as exc:
        return 64 if exc.code else 0
    except (OSError, KeyError, ValueError, configparser.Error) as exc:
        print(f'Benchmark supervision failed: {exc}', file=sys.stderr)
        return 1 if 'args' in locals() and args.action != 'run' else 64


if __name__ == '__main__':
    raise SystemExit(main())
