# r36 — Grok, outside code review 2 (verification) of the Taskmaster 23 run wrapper after the fix round, 2026-12-15

Verdict: COMMIT AFTER FIXES. All r35 fixes LANDED. New: 2 HIGH, 3 MEDIUM, 3 LOW; the reviewer could not run the tests. Each new finding was checked on the rig; dispositions are in the plan review trail.

I've completed the review. The pytest command was refused by the sandbox (don't-ask mode), so the suite is unverified by me; everything below is from reading the code and tests.

## 1. Fix verification (r35)

- **H1 — LANDED.** `benchmarks/run.py` `main` (the `if testing:` block, lines 1037–1069): `directory.mkdir(parents=True, exist_ok=True)` before `Runner`; `metadata['resumed']` set from `not s['fresh']` and appended to the headline by `report` (lines 662–664); `calls/records/outcomes/sessions/gpu/node-hits` all recorded; `validate_fit` and `limit_exceeded` recorded and only warned (lines 1056–1061); B5 omission and a count below 200 stated in the headline (lines 665–669). End-to-end coverage is in `tests/test_benchmark.py` `test_approved_test_full_and_resume`, `test_approved_test_reduced`, `test_approved_test_refusals`, all through `run.main(['--split','test', ...])`.
- **H2 — LANDED.** `benchmarks/supervise.py` `launch`: stop 30, reset-failed 10, start 20, systemd-run 20, and `-p TimeoutStopSec=15` on the restored unit. Pinned by `test_t11_retry_timeouts`.
- **H3 — LANDED as recorded.** `--expand-environment=no` kept in both `transient_command` and `launch`; `test_probe_flags` asserts the opt-in live test's command shares the production flag set. The rig check itself is a claim in the plan's review trail, not something I can re-run.
- **H4 — LANDED.** `runner_args` is back in `benchmarks/run.py` (lines 941–973); `--split test` with any explicit `--phase`, `--arms` or `--limit` calls `p.error` (lines 960–963). `code_identity` records `supervisor_blob` and requires `benchmarks/supervise.py` clean (lines 188–194), while `namespace` hashes only `source_tree` and `runner_blob` (line 200). Pinned by `test_test_cli_no_overrides`, `test_runner_defaults`, `test_code_identity_checks_only_executing_code`, and `test_namespace_uses_existing_fingerprint` (which asserts a changed `supervisor_blob` does not move the namespace).
- **M5 — LANDED.** `result` returns 70 on a missing or non-numeric exit status and on an unrecognised signal (lines 428–434), and `foreground` writes the marker and notifies when the code is 70 and no marker exists for this run (lines 481–486). Pinned by `test_t20_missing_exit_fields` and `test_t16_foreground_marker`.
- **M6 — LANDED.** `recover` treats a tray that survived a failed stop as healthy only when its child is alive and always warns (lines 319–323); `restore_voice` stops an orphan child and refuses to start if it survives (lines 298–303). Pinned by `test_t06_surviving_tray` and `test_t17_orphan_before_launch`.
- **M7 — LANDED.** `scripts` returns a match only when `argv[0]`'s basename starts with `python` and `argv[1]`'s basename is exactly the script (lines 119–122). Pinned by `test_t05_exact_arguments`, which now includes `vim`, `grep` and `python other.py <script>`.
- **M8 — LANDED.** T9 waits on thread 2 reaching `flock` before releasing thread 1; T17 adds the mid-run tray case; T20 adds the killed/137 and missing-field rows; T22 seeds a state file and checks both 143 and 70 with a second signal arriving after the stop was sent.
- **L9 — LANDED.** `System.command` appends the first 300 characters of stderr (lines 52–55), pinned by `test_command_stderr`.

## 2. New findings

**1. HIGH — `benchmarks/supervise.py` `restore` / `recover` / `ready`: a tray that appears during the run is accepted on its old log lines, so a degraded or dead instance is reported as a verified restore.**

`restore` sets `stop_verified` from the recorded status and then calls `recover`. When `stop_verified` is true and `voice()` already sees a tray, `recover` takes this branch:

```319:325:benchmarks/supervise.py
            if trays:
                # Never create a second tray after a partial stop or a new login.
                if not state['stop_verified'] and v['pid'] in trays:
                    warnings.append('Tray survived a failed stop. Please check dictation.')
                    success = bool(children)
                else:
                    success = wait(system, system.now() + 90, partial(ready, system, v, v['inode'], v['size']))
```

`ready` seeks to the recorded offset only when the inode matches and the file is at least that size; otherwise it reads the whole file. The lines that were recorded before the run — `faster-whisper loaded ... device=cuda`, `Ready.`, `Microphone stream started` — are still in that file, so `ready` returns true on the first poll, before the new tray has written anything.

Sequence: voice typing was running, the stop verified, and partway through the 200 questions a login or a manual start brings the tray back. Whisper finds the GPU occupied by the benchmark model and loads on CPU, or the tray starts and its child dies. The restore step sees the tray, `ready` matches the pre-run lines, `status` becomes `restored-verified`, the old failure marker is deleted, and `supervise.py run` exits 73. Exit 73 says only that something was running when the restore began. It does not say dictation is degraded, and the verified status removes the one record that would have said so. This is the case the plan's own KNOWN LIMITS point at ("a CPU fallback is caught by the readiness check and reported as a failed restore"), and the code does not catch it. `test_t17_new_tray` plants the tray with `rig.start()`, which appends fresh good lines, so it passes while this is wrong.

Change: in `recover`'s `stop_verified and trays` branch, pass the log's current size and inode as the offset, exactly as the retry in `restore_voice` does, so only lines written after the restore began count. If `ready` is not reached in 90 seconds, leave the instance running and set `restore-failed`.

**2. HIGH — `benchmarks/supervise.py` `launch` and `restore_voice`: restoring a tray owned by `voice-typer.service` or `voice-to-text.service` has no retry.**

```247:261:benchmarks/supervise.py
def launch(system, v, retry):
    owner = v['owner']
    if owner in OWNERS and not retry:
        control(system, 'start', owner, timeout=20)
        return
    unit = owner if owner in OWNERS else RESTORED
```

On the first attempt for a real unit, `launch` returns immediately after `start`. The retry then stops and resets that unit and starts it once more, but `restore_voice` only enters the retry when the first attempt did not become ready. Both user units are inactive and disabled on this machine, so this is not today's path, but it is code that ships.

Sequence: the tray was owned by `voice-typer.service`. Its `start` exceeds the 20 second command timeout because `TimeoutStartSec` on that unit is the default 90 seconds, so `command` kills the systemctl client while the job carries on and raises `OSError`. `restore_voice` records the warning and retries. The retry issues `stop` against a unit that is still activating; systemd queues the stop behind the start job, and the stop's own timeout is 30 seconds against the unit's 90 second start timeout, so the stop times out too, is swallowed by `suppress(OSError)`, and the following `start` fails because the unit is already up. Both attempts are consumed on the one start. The tray does come up on its own, but `ready` is checked against the log offset captured at retry time, which is the end of the file, so the lines the first start already wrote are never seen. After 90 seconds `status` is `restore-failed` and a critical notification fires for a tray that is actually fine — or, if that first start also came up degraded, the opposite, since nothing re-reads it.

Change: drop the early return so a real unit goes through the same stop, reset and start on every attempt, and keep the log offset from before the first attempt when the retry's `stop` did not succeed.

**3. MEDIUM — `benchmarks/supervise.py` `foreground`: a failure while polling the unit is reported as a failed restore even though the run is still going.**

```463:477:benchmarks/supervise.py
            load = properties(system, UNIT, 'LoadState').get('LoadState')
            if load == 'not-found':
                break
            if not load:
                raise OSError('user manager unavailable')
            system.sleep(1)
        ...
    except (OSError, KeyError, ValueError) as exc:
        print(f'Cannot verify restoration: {exc}', file=sys.stderr)
        state = dict(run_id=run_id, status='unverified')
        code = 70
```

`command` raises `OSError` on any non-zero exit, not only on a dead user manager. `systemctl --user show` returns non-zero whenever the unit is in a failed state (`LoadState=loaded`, `ActiveState=failed`), which is exactly the state the benchmark unit is in while `ExecStopPost` is still running. So the first poll after the runner exits raises, `foreground` breaks out of the wait, writes `~/.local/state/evoharness-bench/last-restore-failed.json` for this run and fires a critical notification, then returns 70. The restore step is still in progress and will delete that marker and notify again on its own result, so the owner gets a false alarm and then a correction. Worse, the `except` assigns `state = dict(run_id=run_id, status='unverified')`, and the `if code == 70` block sits outside the `try`, so the fallback marker overwrites the real state file's contents in the marker. If the restore step is then killed before it writes its own marker, the surviving marker says `unverified` and nothing about which services were running.

Change: treat any response that contains `LoadState=` as an answer and keep waiting; reserve the `OSError` path for a genuinely unreachable user manager. Move the code-70 fallback inside the `try` so it cannot overwrite a marker with the synthetic state.

**4. MEDIUM — `benchmarks/supervise.py` `stop`: the 60 second bound is shortened by the time the stop commands block, so a slow Colibri stop fails the verification.**

`stop` computes `deadline = system.now() + 60` once. `system.now` is `time.monotonic` and `command` blocks inside `subprocess.run`, which does not advance that clock. The tray stop is allowed 30 seconds and the Colibri stop is `min(30, deadline - system.now())`. If the tray takes 29 seconds to stop and Colibri takes 29 seconds, the Colibri call returns with about 2 seconds left of the deadline, the verification poll fails, and the stop step exits 1. The runner never starts, and the restore brings everything back, so nothing is left off — but the whole run is aborted by two services that both stopped well inside the 60 seconds the plan allows. `test_t06_stop_timeout` only checks `rig.clock <= 60`, and the fake's `sleep` is what advances the clock, so the interaction is invisible to it.

Change: bound each wait by 60 seconds of real time from when it starts, instead of one deadline shared with the blocking commands.

**5. MEDIUM — `benchmarks/run.py` `main`: a resumed test run is marked, but the resumed arm's numbers are still printed as if they were measured.**

`report` adds "This run was resumed. Its wall times are not continuous." to the headline, which is what was asked for. The per-arm table underneath is unchanged: a resumed B5 prints its `wall_seconds`, `batched_wall_seconds_per_question` and `provider_seconds` in the same columns as the arms that were actually measured, and the Holm family is computed from the resumed scores. The headline sentence does not name the arm, and nothing in the table marks the row. Someone reading the results table — rather than the headline — takes a partial rerun's B5 as the measurement.

Change: name the resumed arms in that sentence, and print the wall-time cells for a summary with `fresh` false as "resumed" rather than a number.

**6. LOW — `benchmarks/supervise.py` `result`: a runner killed by SIGKILL is reported as exit 70.** `signal.Signals.__members__` is keyed `SIGKILL`, and the code looks up `'SIG' + status`, so `EXIT_STATUS=KILL` misses and falls through to 70. The section 5 table has no row for a killed runner, so this is a mislabel rather than a missed restore, but 70 means "restore unverified", which is the wrong alarm. `test_t20_exit_codes` asserts 137 for that input, so the test pins the wrong value. Look up `status` directly.

**7. LOW — `benchmarks/supervise.py` `restore_voice`: the orphan-child cleanup is skipped when the child has no tray and the tray start then raises.** The `stop_children` call sits in the same `try` as `launch`, and the `except OSError` records the warning and continues to the retry. A `systemd-run` that fails on the first attempt leaves the orphan alive, and the second attempt can then satisfy `ready`'s `all(voice(system))` with the orphan's pid. Move the cleanup ahead of the `try`, and require the matched child to be one the new tray spawned.

**8. LOW — `benchmarks/run.py` `admission`: `RuntimeMaxUSec` accepts a value systemd would show for a zero limit.** The regex `[0-9.]+` with a unit allows `0s`, and `0s` contains no character matched by `[1-9]`, so that one happens to be rejected — but `0h1s` would pass. No current unit emits it; tighten the pattern to require a non-zero number rather than any non-zero digit.

## 3. pytest

UNVERIFIED: could not run. The command was refused — Bash is blocked in this session's permission mode — so I have no output to paste. I did not work around it.

## 4. Verdict

COMMIT AFTER FIXES. Findings 1 and 2 leave dictation degraded or unrecovered while the run reports success or a false failure; both are small, local changes. I found no regression in the development phases: `runner_args` resolves the same defaults for `dev`, `admission` still accepts `--attended-services-stopped` outside the unit, and the calibration, selection and timing flow is unchanged apart from `services` being recorded.

LESSONS APPLIED: none
NOT VERIFIED: the pytest run (Bash denied by the session permission mode); the rig's systemd 255 behaviour claimed in the plan's review trail, which I could not re-run read-only.

---
delegate: provider=grok model=grok-4.7 turns=27 mode=agent tokens in=1246331 out=46850 session=96f18394-7e4e-4091-a317-0b93661f9baf write_dir=None model_source=harness lessons=7 lessons_source=main@25d479a
