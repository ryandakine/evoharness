"""Offline lifecycle tests. Only the explicitly opted-in test uses a user manager."""
import fcntl
import json
import os
import signal
import stat
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

TRAY = 'voice_typer_tray.py'
CHILD = 'voice_typer_whisper.py'
UNIT = 'evoharness-bench.service'
VOICE = 'voice-typer-tray-restored.service'
COLIBRI = 'colibri-hermes.service'
READY = ('11:15 faster-whisper loaded (model=distil-large-v3 device=cuda compute=float16)\n'
         '11:16 Ready. Alt to push-to-talk.\n11:17 Microphone stream started\n')


class Desktop:
    def __init__(self, root):
        self.env = dict(HOME=str(root), XDG_RUNTIME_DIR=str(root / 'runtime'), INVOCATION_ID='inv',
                        DBUS_SESSION_BUS_ADDRESS='unix:session', PATH='/bad', SECRET_KEY='secret',
                        SERVICE_RESULT='success', EXIT_CODE='exited', EXIT_STATUS='0')
        self.state = root / 'runtime/evoharness-bench/state.json'
        self.marker = root / '.local/state/evoharness-bench/last-restore-failed.json'
        self.desktop = root / '.config/autostart/voice-typer-tray.desktop'
        self.desktop.parent.mkdir(parents=True)
        (root / 'runtime').mkdir()
        self.desktop.write_text('[Desktop Entry]\nExec=/venv/python voice_typer_tray.py\n')
        self.log = root / 'voice-to-text-system/voice_typer.log'
        self.log.parent.mkdir()
        self.log.write_text(READY)
        self.pid = 10
        self.procs = {11: ['python', '/app/' + TRAY], 12: ['python', CHILD]}
        self.group = '0::/session.slice/session-1.scope'
        self.colibri = 'active'
        self.events = []
        self.clock = 0
        self.stubborn = set()
        self.loaded = []
        self.ready = READY
        self.polls = 0
        self.signal_on_poll = False

    def read(self):
        return json.loads(self.state.read_bytes())

    def processes(self):
        return self.procs.items()

    def cgroup(self, pid):
        return self.group

    def environ(self, pid):
        return dict(DISPLAY=':0', HOME=self.env['HOME'], API_KEY='leak', PULSE_SERVER='pulse')

    def cwd(self, pid):
        return '/work dir'

    def now(self):
        return self.clock

    def sleep(self, seconds):
        self.clock += seconds

    def send(self, pid, sig):
        self.events.append((pid, sig))
        if pid == 12:
            assert 11 not in self.procs
        if pid not in self.stubborn or sig == signal.SIGKILL:
            self.procs.pop(pid, None)

    def http(self, path, payload=None, *, timeout):
        self.events.append((path, payload))
        assert 0 < timeout <= 60
        if payload:
            self.loaded.remove(payload['model'])
            return {}
        return dict(models=[dict(name=m) for m in self.loaded])

    def command(self, *cmd, **kwargs):
        self.events.append(cmd)
        if cmd[0] == 'systemctl':
            _, user, action, name = cmd[:4]
            assert user == '--user'
            if action == 'show':
                if name == UNIT:
                    self.polls += 1
                    if self.signal_on_poll and self.polls == 1:
                        self.handler(signal.SIGTERM, None)
                    if self.signal_on_poll and self.polls == 2:
                        assert ('systemctl', '--user', 'stop', UNIT) in self.events
                        self.handler(signal.SIGHUP, None)
                    return 'LoadState=' + ('loaded' if self.polls < 3 else 'not-found')
                assert name == COLIBRI
                return 'ActiveState=' + self.colibri
            if name == COLIBRI:
                if action == 'start':
                    self.colibri_start_timeout = kwargs.get('timeout')
                self.colibri = 'active' if action == 'start' else 'inactive'
            elif name != UNIT and action == 'stop':
                self.procs.clear()
            elif action == 'start':
                self.start()
        elif cmd[0] == 'systemd-run' and '--unit=voice-typer-tray-restored' in cmd:
            self.start()
        return ''

    def start(self):
        self.procs.update({11: ['python', TRAY], 12: ['python', CHILD]})
        with self.log.open('a') as f:
            f.write(self.ready)

    def execute(self, argv, env):
        self.executed = argv, env

    def handle(self, sig, handler):
        if handler:
            self.handler = handler
        return None

    def starts(self):
        return [e for e in self.events if e[0] == 'systemd-run' or 'start' in e]


@pytest.fixture
def rig(tmp_path):
    return Desktop(tmp_path)


def invoke(rig, *args):
    from benchmarks import supervise
    return supervise.main(list(args), system=rig)


def stop(rig):
    return invoke(rig, '_stop', '--run-id', 'run1')


def restore(rig):
    return invoke(rig, '_restore', '--run-id', 'run1')


def test_t01_record_before_stop(rig, monkeypatch):
    replacements = []
    replace = os.replace

    def rename(src, dst):
        replacements.append(Path(dst))
        return replace(src, dst)

    monkeypatch.setattr(os, 'replace', rename)
    send = rig.send

    def inspect(pid, sig):
        assert rig.state in replacements
        assert stat.S_IMODE(rig.state.stat().st_mode) == 0o600
        d = rig.read()
        assert d['status'] == 'recorded' and d['run_id'] == 'run1' and d['INVOCATION_ID'] == 'inv'
        assert d['time'] and d['colibri'] == 'active' and rig.colibri == 'active'
        v = d['voice']
        assert v['tray'] and v['whisper'] and v['owner'] == 'session'
        assert v['cwd'] == '/work dir' and v['command'] == ['/venv/python', TRAY]
        assert v['env'] == dict(HOME=rig.env['HOME'], DISPLAY=':0', PULSE_SERVER='pulse')
        assert (v['model'], v['device']) == ('distil-large-v3', 'cuda')
        assert (v['inode'], v['size']) == (rig.log.stat().st_ino, rig.log.stat().st_size)
        send(pid, sig)

    rig.send = inspect
    assert stop(rig) == 0
    assert rig.read()['status'] == 'stopped-verified' and rig.colibri == 'inactive'


def test_t02_desktop(rig):
    rig.desktop.write_text('[Desktop Entry]\nExec="/a b/py" "my app.py" %U %f\nPath=/app dir\n')
    assert stop(rig) == 0
    v = rig.read()['voice']
    assert v['command'] == ['/a b/py', 'my app.py'] and v['cwd'] == '/app dir'


@pytest.mark.parametrize('unit', [None, 'voice-typer.service', VOICE])
def test_t03_stop_order(rig, unit):
    if unit:
        rig.group = '0::/user.slice/' + unit
    else:
        rig.stubborn.add(11)
        rig.sleep = lambda seconds: rig.procs.pop(11, None)
    assert stop(rig) == 0 and not rig.procs
    if unit:
        assert ('systemctl', '--user', 'stop', unit) in rig.events
        assert not any(e[0] == 11 for e in rig.events)
    else:
        assert (11, signal.SIGTERM) in rig.events and (12, signal.SIGTERM) in rig.events


def test_t04_orphan_escalation(rig):
    del rig.procs[11]
    rig.stubborn.add(12)
    assert stop(rig) == 0
    assert [e[1] for e in rig.events if e[0] == 12] == [signal.SIGTERM, signal.SIGKILL]
    assert 0 < rig.clock < 60


def test_t05_exact_arguments(rig):
    rig.procs = {10: ['python', TRAY], 13: ['python', 'stuck_key_watch.py'],
                 14: ['grep', 'mention ' + TRAY], 15: ['python', TRAY + '.bak'],
                 16: ['vim', TRAY], 17: ['grep', TRAY, 'file'], 18: ['python', 'other.py', CHILD],
                 19: ['vim', CHILD], 20: []}
    from benchmarks import supervise
    assert supervise.voice(rig) == ([], [])
    assert supervise.scripts(['/bin/python3.12', '/app/' + CHILD]) == {CHILD}
    assert stop(rig) == 0 and len(rig.procs) == 9
    assert not any(isinstance(e[0], int) for e in rig.events)
    assert not rig.read()['voice']['tray']


def test_t06_stop_timeout(rig):
    rig.stubborn.add(11)
    assert stop(rig) != 0 and rig.clock <= 60
    assert rig.read()['status'] == 'recorded' and 12 in rig.procs
    assert restore(rig) == 0
    assert not any(e[0] == 'systemd-run' for e in rig.events)


def test_t07_ignore_unrelated_state(rig):
    assert restore(rig) == 0
    rig.state.parent.mkdir(parents=True, exist_ok=True)
    rig.state.write_text('{"run_id":"old"}')
    assert restore(rig) == 0 and not rig.events


def test_t08_only_previous_services(rig):
    rig.colibri = 'inactive'
    del rig.procs[11]
    assert stop(rig) == restore(rig) == 0
    assert not rig.starts() and rig.read()['orphan_skipped']


def test_t09_concurrent_restore(rig, monkeypatch):
    import fcntl
    from threading import Event

    assert stop(rig) == 0
    started, release = Event(), Event()
    start = rig.start

    def pause():
        started.set()
        assert release.wait(3)
        start()

    rig.start = pause
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(restore, rig)
        assert started.wait(3)
        reached = Event()
        flock = fcntl.flock

        def observe(file, operation):
            reached.set()
            return flock(file, operation)

        monkeypatch.setattr(fcntl, 'flock', observe)
        second = pool.submit(restore, rig)
        assert reached.wait(2) and not second.done()
        release.set()
        assert first.result() == second.result() == 0
    before = list(rig.events)
    assert restore(rig) == 0 and before == rig.events
    assert len(rig.starts()) == 2 and rig.colibri == 'active'


@pytest.mark.parametrize('mode', ['normal', 'slow', 'offline', 'partial'])
def test_t10_ollama_unload(rig, mode):
    rig.loaded = ['a', 'b']
    assert stop(rig) == 0
    http = rig.http
    start = rig.start
    times = []

    def launch():
        times.append(rig.clock)
        start()

    rig.start = launch

    def request(path, payload=None, **kw):
        if mode == 'offline' or (mode == 'partial' and payload and payload['model'] == 'a'):
            raise OSError
        result = http(path, payload, **kw)
        if not payload and not rig.loaded and (mode == 'slow' or rig.clock < 1):
            return dict(models=[dict(name='a')])
        return result

    rig.http = request
    assert restore(rig) == 0 and 11 in rig.procs
    if mode == 'normal':
        assert [e[1] for e in rig.events if e[0] == '/api/generate'] == [
            dict(model=m, keep_alive=0) for m in ('a', 'b')]
        assert times == [1]
        assert rig.events.index(('/api/ps', None)) < rig.events.index(rig.starts()[-1])
        assert not rig.read()['warnings']
    else:
        assert rig.read()['warnings']
        assert times == [0 if mode == 'offline' else 60]
        if mode == 'partial':
            assert rig.loaded == ['a']


@pytest.mark.parametrize('owner', ['session', VOICE, 'voice-to-text.service'])
def test_t11_launch_owner(rig, owner):
    rig.group = '0::/user.slice/' + owner
    assert stop(rig) == 0
    rig.events.clear()
    if owner == 'voice-to-text.service':
        assert restore(rig) == 0
        assert ('systemctl', '--user', 'start', owner) in rig.events
        return
    command = rig.command

    def missing(*cmd, **kw):
        result = command(*cmd, **kw)
        if cmd[2] in ('stop', 'reset-failed'):
            raise OSError
        return result

    rig.command = missing
    rig.ready = ''
    assert restore(rig) != 0
    starts = [i for i, e in enumerate(rig.events) if e[0] == 'systemd-run']
    assert len(starts) == 2
    for i in starts:
        assert rig.events[i-2:i] == [('systemctl', '--user', a, VOICE) for a in ('stop', 'reset-failed')]
        cmd = rig.events[i]
        assert {'--collect', '--working-directory=/work dir', '--setenv=DISPLAY=:0'} <= set(cmd)
        assert cmd[-2:] == ('/venv/python', TRAY)


@pytest.mark.parametrize('lines', [READY.split('Microphone')[0], READY.split('\n', 1)[1],
                                   READY.replace('Ready.', ''), '\n'.join(reversed(READY.splitlines()))])
def test_t12_incomplete_readiness(rig, lines):
    rig.ready = lines
    assert stop(rig) == 0 and restore(rig) != 0
    assert rig.read()['status'] == 'restore-failed' and rig.clock == 180
    assert len(rig.starts()) == 3


@pytest.mark.parametrize('bad', [READY.replace('cuda', 'cpu'), READY.replace('distil-large-v3', 'tiny')])
def test_t13_degraded_left_running(rig, bad):
    rig.ready = bad
    assert stop(rig) == 0 and restore(rig) != 0
    assert rig.read()['status'] == 'restore-failed' and set(rig.procs) == {11, 12}
    assert rig.events.count(('systemctl', '--user', 'stop', VOICE)) == 1


@pytest.mark.parametrize('mode', ['old', 'short', 'rotated'])
def test_t14_log_position(rig, mode):
    rig.log.write_text(READY * 3)
    assert stop(rig) == 0
    if mode == 'old':
        rig.ready = ''
        assert restore(rig) != 0
    else:
        if mode == 'rotated':
            rig.log.rename(rig.log.with_suffix('.old'))
            rig.ready = READY * 4
        else:
            rig.log.write_text('')
        assert restore(rig) == 0


def test_t15_dead_after_ready(rig):
    start = rig.start

    def died():
        start()
        del rig.procs[12]

    rig.start = died
    assert stop(rig) == 0 and restore(rig) != 0
    assert rig.read()['status'] == 'restore-failed'


def test_t16_failure_marker(rig):
    rig.ready = ''
    assert stop(rig) == 0 and restore(rig) != 0
    assert json.loads(rig.marker.read_bytes())['run_id'] == 'run1'
    assert any(e[0] == 'notify-send' and 'critical' in e for e in rig.events)
    rig.ready = READY
    assert stop(rig) == restore(rig) == 0 and not rig.marker.exists()


def test_t17_interference(rig):
    assert stop(rig) == 0
    rig.procs[12] = ['python', CHILD]
    rig.colibri = 'active'
    rig.env.update(SERVICE_RESULT='exit-code', EXIT_STATUS='7')
    assert restore(rig) == 0
    d = rig.read()
    assert d['before_restore'] == dict(voice=True, colibri='active')
    assert [d[k] for k in ('SERVICE_RESULT', 'EXIT_CODE', 'EXIT_STATUS')] == ['exit-code', 'exited', '7']


def test_t18_transient_command(rig, capsys):
    import shlex
    assert invoke(rig, 'run', '--dry-run', '--max-hours', '1.5', '--', '--split', 'test',
                  '--owner-approved-decision', 'a'*64) == 0
    cmd = shlex.split(capsys.readouterr().out.splitlines()[-1])
    assert cmd[0] == 'systemd-run'
    assert {'--user', '--collect', '--no-block', '--expand-environment=no', '--unit=evoharness-bench', 'Type=exec',
            'TimeoutStartSec=120', 'TimeoutStopSec=330', 'RuntimeMaxSec=5400'} <= set(cmd)
    pre, post = [s for s in cmd if s.startswith(('ExecStartPre=', 'ExecStopPost='))]
    assert '_stop --run-id' in pre and '_restore --run-id' in post
    assert pre.split()[-1] == post.split()[-1] == cmd[cmd.index('--run-id')+1]
    assert cmd[cmd.index('_exec')+3:] == ['--', '--split', 'test', '--owner-approved-decision', 'a'*64]


def test_t19_exec_allowlist(rig):
    invoke(rig, '_exec', '--run-id', 'run1', '--', '--limit', '5')
    argv, env = rig.executed
    assert set(env) == {'PATH', 'HOME', 'INVOCATION_ID', 'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS'}
    assert env['PATH'] != '/bad' and argv[1].endswith('/run.py') and argv[2:] == ['--limit', '5']


# One lock for the rig's graphics card, shared with ~/bin/gpu-lease and colibri-hermes.service.
GPU_LEASE = 'gpu-lease.lock'


def lease_held(path):
    with path.open('a') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
        return False


def test_t31_exec_holds_gpu_lease_through_exec(rig):
    # The run must own the card while run.py works, so the 8 AM timer or the phone switch
    # cannot start Colibri on it mid-run. The lock has to survive execve into run.py.
    lease = Path(rig.env['XDG_RUNTIME_DIR']) / GPU_LEASE
    invoke(rig, '_exec', '--run-id', 'run1', '--', '--limit', '5')
    assert rig.executed
    assert lease_held(lease)
    assert lease.read_text().startswith('evoharness-bench pid=')
    fds = [int(fd) for fd in os.listdir('/proc/self/fd')
           if os.path.realpath(f'/proc/self/fd/{fd}') == str(lease.resolve())]
    assert fds and all(os.get_inheritable(fd) for fd in fds)
    for fd in fds:
        os.close(fd)
    assert not lease_held(lease)


def test_t32_exec_refuses_busy_gpu(rig, capsys):
    lease = Path(rig.env['XDG_RUNTIME_DIR']) / GPU_LEASE
    lease.write_text('colibri-hermes pid=42 since=2026-12-16T08:00:00-07:00\n')
    with lease.open('r+') as holder:
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert invoke(rig, '_exec', '--run-id', 'run1', '--', '--limit', '5') == 1
    assert not hasattr(rig, 'executed')
    assert 'colibri-hermes pid=42' in capsys.readouterr().err
    assert lease.read_text().startswith('colibri-hermes pid=42')


def test_t33_restore_gives_colibri_time_to_start(rig):
    # colibri-hermes loads the model and points Hermes at it before systemd calls it active:
    # 32-37 s measured 2026-12-16. A 15 s start timeout reported a healthy restore as failed.
    assert stop(rig) == 0
    assert restore(rig) == 0
    assert rig.colibri == 'active' and rig.colibri_start_timeout >= 60


@pytest.mark.parametrize('changes,signum,expected', [
    (dict(EXIT_CODE='killed', EXIT_STATUS='KILL'), 0, 137),
    (dict(EXIT_STATUS=None), 0, 70), (dict(EXIT_STATUS='oops'), 0, 70),
    (dict(EXIT_CODE='killed', EXIT_STATUS='oops'), 0, 70), (dict(EXIT_CODE=None), 0, 70),
    ({}, 0, 0), (dict(EXIT_STATUS='7'), 0, 7), (dict(SERVICE_RESULT='timeout'), 0, 124),
    (dict(before_restore=dict(voice=True, colibri='inactive')), 0, 73),
    (dict(before_restore=dict(voice=False, colibri='active')), 0, 73),
    (dict(stop_verified=False), 0, 69), (dict(run_id='old'), 0, 69),
    (dict(status='recorded', voice=dict(tray=False, whisper=False), colibri='inactive'), 0, 69),
    (dict(status='restoring'), 0, 70), (dict(status='restore-failed'), 15, 70),
    ({}, 2, 130), ({}, 15, 143), ({}, 1, 129)])
def test_t20_exit_codes(changes, signum, expected):
    from benchmarks import supervise
    state = dict(run_id='run1', status='restored-verified', stop_verified=True,
                 EXIT_STATUS='0', EXIT_CODE='exited', SERVICE_RESULT='success',
                 before_restore=dict(voice=False, colibri='inactive'))
    state.update(changes)
    assert supervise.result(state, 'run1', signum) == expected


def test_t21_launch_refusals(rig):
    for options in [[], ['--max-hours', 'nan'], ['--max-hours', '0']]:
        assert invoke(rig, 'run', *options, '--', '--split=test', '--owner-approved-decision', 'a'*64) == 64
    assert not rig.events

    def busy(*cmd, **kwargs):
        assert cmd[0] == 'systemd-run'
        raise OSError('already loaded')

    rig.command = busy
    assert invoke(rig, 'run', '--', '--limit', '5') == 64


@pytest.mark.parametrize('status,code', [('restored-verified', 143), ('restore-failed', 70)])
def test_t22_wait_after_signal(rig, status, code):
    from benchmarks import supervise
    rig.signal_on_poll = True
    supervise.write(rig.state, dict(run_id='run1', status=status, stop_verified=True))
    assert supervise.foreground(rig, 'run1', ['systemd-run']) == code
    assert rig.polls == 3 and rig.events.count(('systemctl', '--user', 'stop', UNIT)) == 1


def test_t30_dry_run(rig, capsys):
    assert invoke(rig, 'run', '--dry-run', '--', '--limit', '5') == 0
    assert rig.events and all(e[:3] == ('systemctl', '--user', 'show') for e in rig.events)
    assert not rig.state.exists() and 'systemd-run' in capsys.readouterr().out
    assert invoke(rig, 'run', '--dry-run', '--', '--limit', '-1') == 64


def probe_command(marker):
    from benchmarks.supervise import transient_command
    return transient_command('eh-probe-' + uuid.uuid4().hex, 1, ['/usr/bin/true'], ['/usr/bin/touch', str(marker)],
                             [sys.executable, '-c', 'import os, signal; os.kill(os.getpid(), signal.SIGKILL)'])


@pytest.mark.skipif(os.environ.get('EVOHARNESS_LIVE_SYSTEMD') != '1', reason='opt-in user manager check')
def test_live_stop_post_after_sigkill(tmp_path):
    from benchmarks.supervise import System, wait
    marker = tmp_path / 'post'
    system = System()
    system.command(*probe_command(marker))
    assert wait(system, system.now() + 15, marker.is_file)


@pytest.mark.parametrize('owner', ['session', 'voice-typer.service'])
def test_t11_retry_timeouts(rig, owner):
    rig.group = '0::/user.slice/' + owner
    rig.colibri = 'inactive'
    assert stop(rig) == 0
    command = rig.command
    calls = []
    rig.ready = ''

    def observe(*cmd, **kw):
        if cmd[0] == 'systemd-run':
            calls.append(('systemd-run', kw.get('timeout')))
            assert 'TimeoutStopSec=15' in cmd
        elif cmd[0] == 'systemctl' and cmd[2] != 'show':
            assert cmd[3] == (VOICE if owner == 'session' else owner)
            calls.append((cmd[2], kw.get('timeout')))
        result = command(*cmd, **kw)
        if cmd[0] == 'systemd-run' or 'start' in cmd:
            rig.ready = READY
        return result

    rig.command = observe
    assert restore(rig) == 0
    reset = [('stop', 30), ('reset-failed', 10)]
    if owner == 'session':
        assert calls == (reset + [('systemd-run', 20)]) * 2
    else:
        assert calls == [('start', 20), *reset, ('start', 20)]


@pytest.mark.parametrize('child', [True, False])
def test_t06_surviving_tray(rig, child):
    if not child:
        del rig.procs[12]
    rig.stubborn.add(11)
    assert stop(rig) == 1
    assert restore(rig) == (0 if child else 1)
    assert any('check dictation' in w for w in rig.read()['warnings'])


def test_t17_orphan_before_launch(rig):
    assert stop(rig) == 0
    rig.procs[12] = ['/usr/bin/python3', CHILD]
    rig.stubborn.add(12)
    rig.events.clear()
    assert restore(rig) == 0
    escalation = rig.events.index((12, signal.SIGKILL))
    assert rig.events.index((12, signal.SIGTERM)) < escalation < rig.events.index(rig.starts()[0])
    assert rig.clock >= 5


def test_t17_new_tray(rig):
    from benchmarks import supervise
    rig.colibri = 'inactive'
    assert stop(rig) == 0
    rig.start()
    assert restore(rig) == 0 and not rig.starts()
    assert rig.read()['before_restore']['voice']
    assert supervise.result(rig.read(), 'run1', 0) == 73


@pytest.mark.parametrize('missing', ['EXIT_STATUS', 'EXIT_CODE'])
def test_t20_missing_exit_fields(missing):
    from benchmarks import supervise
    state = dict(run_id='run1', status='restored-verified', stop_verified=True,
                 EXIT_STATUS='0', EXIT_CODE='exited', SERVICE_RESULT='success',
                 before_restore=dict(voice=False, colibri='inactive'))
    del state[missing]
    assert supervise.result(state, 'run1', 0) == 70


@pytest.mark.parametrize('previous', [None, 'old', 'run1'])
def test_t16_foreground_marker(rig, previous):
    from benchmarks import supervise
    supervise.write(rig.state, dict(run_id='run1', status='restoring'))
    if previous:
        supervise.write(rig.marker, dict(run_id=previous))
    assert supervise.foreground(rig, 'run1', ['systemd-run']) == 70
    assert json.loads(rig.marker.read_bytes())['run_id'] == 'run1'
    assert sum(e[0] == 'notify-send' for e in rig.events) == (previous != 'run1')


@pytest.mark.parametrize('timeout', [False, True])
def test_command_stderr(monkeypatch, timeout):
    from benchmarks import supervise

    def fail(cmd, **kwargs):
        err = 'x' * 300 + 'omitted'
        if timeout:
            raise subprocess.TimeoutExpired(cmd, 5, stderr=err.encode())
        raise subprocess.CalledProcessError(1, cmd, stderr=err)

    monkeypatch.setattr(subprocess, 'run', fail)
    with pytest.raises(OSError) as exc:
        supervise.System().command('fake')
    assert 'x' * 300 in str(exc.value) and 'omitted' not in str(exc.value)


def test_probe_flags(tmp_path):
    from benchmarks import supervise
    cmd = probe_command(tmp_path / 'post')
    expected = supervise.unit_command('run1', 1, [])
    def flags(argv):
        return [a.split('=')[0] for a in argv[:argv.index('--')]]
    assert flags(cmd) == flags(expected)
    assert '--expand-environment=no' in cmd and '--no-block' in cmd
    assert not any('supervise.py' in arg for arg in cmd)
