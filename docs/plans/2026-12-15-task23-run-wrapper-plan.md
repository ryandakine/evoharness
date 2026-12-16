# PLAN — Taskmaster 23: benchmark run wrapper (supervisor)

Date: 2026-12-15. Status: v3, built and reviewed twice; live check pending. v2 answered the outside plan review (r34, NO-GO on v1). v3 adds two sections
written after the build was read: "Test execution path" and "Consequence for the development evidence".
Parent: `2026-12-10-wp1-benchmark-amendment.md` section 7 and amendment C2.
Source of the requirements: Taskmaster 23 (Codex r11 findings 1 to 4).
Owner words (Ryan, 2026-12-15): "let's do the run wrapper built before the 200 questions."

## Goal

One command runs a benchmark phase on the rig with Colibri and voice typing stopped, and puts back
whatever was running before, whatever happens to the run. The runner accepts `--split test` only
when that supervisor is alive and supervising it.

Done means: the offline tests below pass, the live check with Ryan present passes, and the runner
no longer refuses `--split test` outright but refuses it in every case listed under "Runner gate".

## Facts checked on the rig (2026-12-15, throwaway transient user units, systemd 255)

- `ExecStopPost=` ran after the main process was killed with SIGKILL, after a failing
  `ExecStartPre=` (the main command never ran), after `RuntimeMaxSec=` expired, and after
  `systemctl --user stop`.
- `ExecStopPost=` sees how the main process ended: exit 7 gave `SERVICE_RESULT=exit-code
  EXIT_CODE=exited EXIT_STATUS=7`; the time limit gave `timeout killed TERM`; a stop gave
  `success killed TERM`.
- A process started from `ExecStopPost=` as its own transient unit was still active after the parent
  unit was cleaned up.
- With `--collect`, a failed unit was unloaded (`LoadState=not-found`) and the same name started
  again at once. A second start while the first was active failed: "was already loaded".
- From inside the main process, with an environment of only `PATH`, `HOME`, `XDG_RUNTIME_DIR` and
  `DBUS_SESSION_BUS_ADDRESS`, `systemctl --user show <unit>` answered: `ActiveState=active`,
  `Type=exec`, `InvocationID`, `RuntimeMaxUSec`, `TimeoutStopUSec`, a non-empty `ExecStopPost`.
  `/proc/self/cgroup` ended in the unit name.
- Voice typing is a Cinnamon autostart entry, `~/.config/autostart/voice-typer-tray.desktop`
  (`Exec=<venv python> voice_typer_tray.py`). The tray starts `voice_typer_whisper.py` as a child with
  a relative path, so the working directory matters. `voice-typer.service` and
  `voice-to-text.service` exist as user units and are inactive.
- `scripts/stuck_key_watch.py` (second autostart entry) only calls `notify-send` and `xinput`; it
  does not start the tray and uses no GPU.
- When usable, voice typing appends to `~/voice-to-text-system/voice_typer.log`:
  `faster-whisper loaded (model=distil-large-v3 device=cuda ...)`, then `Ready. Alt to push-to-talk.`,
  then `Microphone stream started`. Those lines carry a time without a date. A healthy start took
  about six seconds.
- `colibri-server.service` is a systemd user unit, inactive and disabled today.
- `benchmarks/run.py` refuses `--split test` outright today (the `p.error` after `parse_args`).

## Design

### 1. systemd is the supervisor

New file `benchmarks/supervise.py`, standard library only. `supervise.py run [--max-hours H] --
<runner args>` creates a run id and starts one transient user unit with a fixed name,
`evoharness-bench.service`:

`systemd-run --user --collect --no-block --unit=evoharness-bench -p Type=exec
-p TimeoutStartSec=120 -p TimeoutStopSec=330 [-p RuntimeMaxSec=<H hours>] -p ExecStartPre=...
-p ExecStopPost=... <ExecStart>`

| Unit part | Command | Purpose |
|---|---|---|
| `ExecStartPre=` | `supervise.py _stop --run-id <id>` | record state, stop services, verify stopped |
| `ExecStart=` | `supervise.py _exec -- <runner args>` | builds the credential-free environment and `execve`s `benchmarks/run.py`, so the runner is the unit's main process |
| `ExecStopPost=` | `supervise.py _restore --run-id <id>` | the only restore path |

- `_exec` passes exactly `PATH` (fixed value), `HOME`, `INVOCATION_ID`, `XDG_RUNTIME_DIR` and
  `DBUS_SESSION_BUS_ADDRESS`. Nothing else survives; no key can leak in.
- `--max-hours` is required with `--split test`; without it `run` refuses before launching.
- Restore runs in exactly one place, `ExecStopPost=`. The foreground process never restores, so
  there is no second restore to race with (r11 finding 2).
- The foreground process then polls until the unit is gone, and reads the result from the state
  file. It does not depend on `systemd-run`'s exit status. If the foreground process is killed, the
  unit keeps running and still restores.
- A second `run` while the unit exists fails in `systemd-run` ("already loaded"), before anything is
  stopped, because stopping only happens inside the unit.
- `--dry-run` validates the arguments, reads the live service state without changing it, and prints
  the `systemd-run` command. Test fakes live only in the test file.

### 2. State file

`$XDG_RUNTIME_DIR/evoharness-bench/state.json`, mode 0600, written atomically (temp file plus rename)
before anything is stopped. Holds the run id, `INVOCATION_ID`, time, and for voice typing: whether
the tray and the Whisper child were running; the owner (a systemd user unit name read from
`/proc/<pid>/cgroup`, or the session); the tray's working directory; an allowlist of its environment
read from `/proc/<pid>/environ` (`DISPLAY`, `XAUTHORITY`, `DBUS_SESSION_BUS_ADDRESS`,
`XDG_RUNTIME_DIR`, `XDG_SESSION_TYPE`, `WAYLAND_DISPLAY`, `HOME`, `USER`, `PATH`, `LANG`,
`XDG_CURRENT_DESKTOP`, `PULSE_SERVER`); the launch command parsed from the `.desktop` file
(`shlex`, `%` field codes dropped, `Path=` honored); the model name and device from the last
`faster-whisper loaded` line in the log; the log's inode and size. For Colibri: its `ActiveState`.

`status` only moves forward: `recorded` → `stopped-verified` → `restoring` → `restored-verified`
or `restore-failed`. The restore step also records how the runner ended (the three `ExecStopPost=`
variables) and whether the services were still stopped when it began.

The runtime directory is a tmpfs: after a reboot there is no stale file, and login starts voice typing
through the normal autostart.

### 3. Stop (r11 finding 3)

- Record state first.
- Stop the supervisor before its child. A tray owned by a systemd user unit (`voice-typer.service`,
  `voice-to-text.service`, or the transient unit from an earlier restore) is stopped with
  `systemctl --user stop <unit>`; a session-owned tray gets SIGTERM. Wait until the tray is gone
  before touching the Whisper child. Then SIGTERM the child if it is still there, SIGKILL after a
  short grace. A Whisper child without a tray is stopped too.
- Colibri: `systemctl --user stop colibri-server.service` if its `ActiveState` was not `inactive`
  or `failed`.
- Processes are matched by script file name in their argument list (`voice_typer_tray.py`,
  `voice_typer_whisper.py`), never by substring of the whole command line, never the caller itself.
- Verify, polled up to 60 seconds: no such process, Colibri `ActiveState` in `inactive`/`failed`.
  Not verified means the stop step exits non-zero and the runner does not start.
- `stuck_key_watch.py` is left alone.

### 4. Restore (r11 findings 1 and 3)

- Acts only on a state file whose run id is this run's. Missing or another run's file means the stop
  step never got as far as stopping anything: do nothing, exit 0.
- Takes an exclusive lock on the state file. Does nothing if `status` is already
  `restored-verified`.
- First records whether a voice typing process or an active Colibri is present now. They were
  verified stopped at the start, so their presence means something started them during the run.
- Only what was running before is started again. Colibri: `systemctl --user start` if it was active.
  A tray that was owned by a real user unit is started with `systemctl --user start <that unit>`.
  If only a Whisper child without a tray was running before, voice typing is not started and the
  state says so.
- Before starting voice typing: ask Ollama what is loaded (`GET /api/ps`), send `keep_alive: 0` for
  each model, poll until nothing is loaded, up to 60 seconds. Ollama unreachable or slow: record a
  warning and carry on; a dead Ollama must never block the restore.
- Session-owned tray: `systemctl --user stop` and `reset-failed` on
  `voice-typer-tray-restored.service` (errors ignored), then start the recorded launch command as
  that transient unit with `--collect`, the recorded working directory and the recorded environment.
  It is outside the benchmark unit's control group and survives its cleanup.
- Verify readiness from the log, reading from the recorded size (from the start if the file is now
  smaller or has another inode): `faster-whisper loaded` with the recorded model name and
  `device=cuda`, then `Ready.`, then `Microphone stream started`. Then check both processes are
  still alive. Bound: 90 seconds. One retry (stop, reset, start again) if not reached.
- Wrong model, `device=cpu`, or no readiness after the retry: `status` is `restore-failed`. A running
  but degraded instance is left running (weak dictation beats none). Then: a marker file
  `~/.local/state/evoharness-bench/last-restore-failed.json` (survives a reboot), a critical
  `notify-send` (best effort), non-zero exit. A verified restore deletes an old marker.

### 5. Exit codes of `supervise.py run`

Read from the state file after the unit is gone.

| Case | Code |
|---|---|
| runner 0, restore verified, services stayed stopped | 0 |
| runner non-zero, restore verified | the runner's code |
| time limit reached, restore verified | 124 |
| runner 0 but voice typing or Colibri was running when the restore began | 73 |
| stop step failed, runner never started; restore verified or nothing had been stopped | 69 |
| state for this run is anything but `restored-verified` and something had been stopped | 70 (wins over every other code) |
| refused before launch (bad arguments, `--split test` without `--max-hours`, unit already exists) | 64 |
| INT, TERM or HUP to the foreground process | 130, 143, 129 |

On a signal the foreground process issues `systemctl --user stop evoharness-bench.service` once,
ignores further signals, and keeps waiting until the unit is gone, so the benchmark has ended and
the restore has run before it exits.

### 6. Runner gate (amendment C2)

Replace the outright refusal in `benchmarks/run.py`. `--split test` is admitted only if all hold:

1. `INVOCATION_ID` is set and `/proc/self/cgroup` ends in `/evoharness-bench.service`.
2. `systemctl --user show evoharness-bench.service` reports `ActiveState=active`, the same
   `InvocationID`, a non-empty `ExecStopPost`, and a finite `RuntimeMaxUSec` (a dead or incomplete
   supervisor fails here).
3. The state file's `INVOCATION_ID` equals it and `status` is `stopped-verified` (a stale file fails
   here).
4. A live recheck with the matching rules of section 3 finds no voice typing process and Colibri
   `ActiveState` in `inactive`/`failed`.
5. The existing requirement stands: a complete, matching `dev-decision.json` with GPU and cache
   checks passed.
6. `--owner-approved-decision <sha256>` equals the SHA-256 of the exact bytes the decision loader
   parsed. This is a drift guard, not a lock: it ties Ryan's go to one decision file, so a later
   development run cannot be tested on the strength of an earlier go.

`--attended-services-stopped` never admits `--split test`. Each failure has its own error message.
The results record what admitted the run, for both splits: supervisor (unit name, invocation id,
decision hash) or operator attestation. Under the supervisor the development split is admitted by
checks 1 to 4; the attestation flag keeps working for hand-run development phases.

### 7. Testability

All process, systemd, HTTP and file-system reads of `/proc` go through one small injectable object.
Tests supply fakes; production code contains none.

### 8. Test execution path (added in v3; the builder had to write it, v2 did not specify it)

Before task 23 the runner had no code behind `--split test`. Admitting the split therefore needs the
test run itself. It follows the parent plan, section 7:

- Inputs come from the approved `dev-decision.json`: `selection` (base, best, `a_best`) and
  `projection` (`test_count`, `vote_arm`, `stop_for_owner`). `stop_for_owner` true refuses the run.
- Questions: the first `test_count` rows with `split == "test"` in the frozen file order.
- Arms: A, B3, B5, C, D, E on the selected base; B5 is left out when `vote_arm` is B3; A-best on the
  best model when `selection.a_best` is true. No `--arms`, `--limit` or development phase is accepted
  with `--split test`.
- Same calibrated models, context sizes and output limit as development. Namespace computed with
  `split="test"`, so caches and logs are separate. Output goes to `<output>/test/`.
- The report names the split and records the admission (unit, invocation id, decision hash).

### 9. Consequence for the development evidence (added in v3)

The runner's identity covers the bytes of `benchmarks/run.py` (`runner_blob`) and the tree of
`src/evoharness`. The gate changes `run.py`, so the development decision of 2026-12-14 (made on
`eafd44d`) no longer matches and the runner will refuse it as stale. This is the parent plan's own rule
("a code or model update ... invalidates development evidence").

- All code changes, both code reviews and the live check come first. Then one commit.
- Then the development phases (calibrate, select, time) run again on that commit, under the
  supervisor. No change to `run.py` or `src/evoharness` after that, or the evidence is void again.
- The base model is selected again by the rule on the new run.
- Considered and not done: putting the gate and the test path in a separate file so `run.py` stays
  byte-identical. It would keep the old evidence, but it moves the code that runs the test outside the
  identity and copies the runner's setup; it sidesteps the rule instead of meeting it.

## Tests (written first, each must fail before its code exists)

| # | Test |
|---|---|
| T1 | State is written before the first stop command, atomically, mode 0600, with run id, invocation id, environment allowlist, working directory, parsed launch command, model and device, log inode and size |
| T2 | `.desktop` parsing: quoted arguments, `%` field codes dropped, `Path=` used when present |
| T3 | Stop order: the tray is confirmed gone before the Whisper child is signaled; a unit-owned tray is stopped through `systemctl`, not a signal |
| T4 | A Whisper child without a tray is stopped; a child that ignores SIGTERM gets SIGKILL |
| T5 | Process matching: `stuck_key_watch.py`, the caller, and a command line that merely mentions `voice_typer_tray.py` as text are not matched |
| T6 | Stop not verified in the bound → stop step non-zero, `status` stays `recorded` |
| T7 | Restore with no state file or another run's file → no command issued, exit 0 |
| T8 | Restore starts only what was running before (Colibri inactive before → no start; orphan Whisper before → voice typing not started) |
| T9 | Restore is a no-op on `restored-verified`; two concurrent restores issue one start |
| T10 | Ollama: each loaded model gets `keep_alive: 0`, the tray start waits until `/api/ps` is empty; slow unload → warning and carry on after the bound; unreachable → warning and carry on |
| T11 | The restored unit is stopped and reset before each start; the start carries the recorded environment, working directory and launch command; a real-unit owner is started with `systemctl` |
| T12 | Readiness needs all three lines after the recorded position; missing `Microphone stream started` → retry, then `restore-failed` |
| T13 | Wrong model name or `device=cpu` → `restore-failed`, and no stop is issued for the degraded instance |
| T14 | Lines before the recorded position do not count; a truncated or replaced log is read from the start |
| T15 | A process that dies after the last line → `restore-failed` |
| T16 | `restore-failed` writes the marker file and attempts `notify-send`; a verified restore deletes an old marker |
| T17 | Services found running when the restore begins are recorded |
| T18 | The `systemd-run` command: `--collect`, `--no-block`, `Type=exec`, both timeouts, `RuntimeMaxSec` from `--max-hours`, all three command parts with the run id |
| T19 | `_exec` environment is exactly the five names; a planted key variable is absent |
| T20 | Exit codes: every row of the table in section 5, including `status` left at `restoring` → 70 |
| T21 | `--split test` without `--max-hours` → 64, nothing launched; "already loaded" from `systemd-run` → 64 |
| T22 | TERM to the foreground process → one unit stop issued, further signals issue nothing and do not end the wait, exit only after the unit is gone |
| T23 | Gate: no `INVOCATION_ID` → refused; wrong control group → refused |
| T24 | Gate: unit not active, another `InvocationID`, empty `ExecStopPost`, or no time limit → each refused |
| T25 | Gate: state file from another invocation, or status not `stopped-verified` → refused |
| T26 | Gate: a voice typing process present, or Colibri `active` or `deactivating` → refused |
| T27 | Gate: `--split test --attended-services-stopped` without a supervisor → refused |
| T28 | Gate: missing or wrong `--owner-approved-decision` → refused; right hash of the parsed bytes → admitted |
| T29 | Admission is recorded for both splits; development without supervisor and without the attestation flag is still refused as today |
| T30 | `--dry-run` issues no state-changing command |

One opt-in live test (skipped by default, like the existing live Ollama test): a throwaway transient
unit whose main process is killed with SIGKILL still runs its `ExecStopPost=`.

## Live check with Ryan present (acceptance, about 10 minutes without dictation)

1. Five development questions under the supervisor: services stop, the run passes, restore verified,
   Ryan dictates one sentence.
2. Same run again, `kill -9` on the runner half way: the unit fails, restore verified, Ryan dictates.
3. Same run again, `kill -9` on the foreground `supervise.py run`: the unit finishes, restore verified.

## Order of work

1. Tests T1 to T30, failing. 2. `supervise.py`. 3. Runner gate. 4. Offline suite green.
5. Two outside code reviews in sequence at most; the first brief carries the r34 findings and asks
whether each landed. 6. Live check. 7. Commit. 8. Development phases again under the supervisor (section 9).
9. Ryan reviews the new decision file. 10. Ryan's go for the 200 test questions.

## Owner decision pending

- One mode only: Colibri and voice typing both stop (Claude's recommendation; the development
  evidence was measured with voice typing off, and r34 agrees that dropping the daytime mode breaks
  nothing else). Asked 2026-12-15, answer pending. Keeping a daytime mode later means a mode field in
  the state file, a relaxed gate check 4 for development only, and refusing it with `--split test`.

## KNOWN LIMITS

- After a restore the tray is owned by a transient systemd unit until the next login, not by the
  Cinnamon session. The next stop handles both owners.
- Readiness is read from the log; only a spoken sentence proves dictation end to end.
- If the systemd user manager dies, or Ryan logs out during a run, the restore cannot reach a
  desktop: the marker file records the failure and the next login starts voice typing by autostart.
- Voice typing started by hand or by a new login in the middle of a run is not prevented. It is
  caught by the existing GPU residency check and recorded when the restore begins (exit 73).
- The owner hash in gate check 6 can be computed by anyone; it guards against drift, not misuse.

- From r35 (LOW, not fixed): `%` in the checkout path would be read as a systemd specifier in the
  start and stop commands; Colibri found `deactivating` before a run is started again afterwards; the
  `.desktop` file is read even when a real unit owns the tray; a `PermissionError` on a `/proc` entry is
  not caught; `_exec` takes an unused `--run-id`.
- From r36 (not fixed): a tray owned by `voice-typer.service` or `voice-to-text.service` gets a weak
  restore retry (those units are disabled here); one status poll slower than 5 seconds makes the
  foreground process report a failed restore while the unit carries on and restores normally; the
  stop step shares one 60-second bound across its blocking commands and fails safe if they use it up;
  a resumed test run is flagged in the headline but its table rows are not marked one by one; an orphan
  Whisper child is cleared inside the same attempt as the start.
- A tray that appears in the middle of a run is not preceded by an Ollama unload; a CPU fallback is
  caught by the readiness check and reported as a failed restore.
- The gate helpers in `supervise.py` are outside the namespace. Their blob hash is recorded with
  each admission, so a change is visible, but it does not invalidate development evidence.

## Not in this plan

Changes to scoring, arms, the decision file format, or the voice typing program itself. Remote
alerts. A dirty-checkout check in the supervisor (code identity stays the runner's job).

## Estimated size

About 450 lines in `supervise.py`, 60 in `run.py`, 650 in `tests/test_supervise.py`.

## Review trail

| Step | Status |
|---|---|
| Outside plan review | r34 Gemini Neon on v1: NO-GO, 7 HIGH, 4 MEDIUM, 1 LOW (`reviews/2026-11-27-six-fixes/r34-neon-plan-task23-wrapper.md`) |
| r34 systemd claims marked "could not run" | run on the rig 2026-12-15 with throwaway units; results under "Facts checked" |
| r34 HIGH 1, environment stripped from the runner | accepted: `_exec` with a five-name allowlist, T19 |
| r34 HIGH 2, unit lifecycle and exit code | accepted: `--collect` (probed: a failed unit unloads), result read from the state file, restored unit stopped and reset before each start, stop-failed case has code 69 |
| r34 HIGH 3, stop timeout kills the restore | accepted: explicit `TimeoutStartSec`, `TimeoutStopSec`, `Type=exec`, T18 |
| r34 HIGH 4, readiness | accepted: third log line, position by size and inode, recorded model name, liveness recheck, T12 to T15 |
| r34 HIGH 5, session environment and launch parsing | accepted: environment from `/proc`, `.desktop` parsing, persistent failure marker, T1, T2, T16 |
| r34 HIGH 6, Ollama unload race | accepted: list, unload each, poll, never block, T10 |
| r34 HIGH 7, stale state across runs | accepted: run id check in restore and in the foreground process, T7, T20 |
| r34 MEDIUM 8, unit-owned tray, orphan child, kill escalation | accepted: section 3, T3, T4 |
| r34 MEDIUM 9, signals to the foreground process | accepted: `--no-block` and polling (no waiting child in the terminal's process group), latched signal, T22 |
| r34 MEDIUM 10, gate details | accepted: section 6, T24, T26, T27, T29 |
| r34 MEDIUM 11, loose edges | stuck-key watcher read: cannot start the tray; dirty-checkout check cut; owner hash kept as a named drift guard because the parent plan requires Ryan's decision per decision file, now hashing the parsed bytes; mode decision still with Ryan |
| r34 LOW 12, fakes in production dry-run | accepted: section 1 |
| Added beyond r34 | services found running when the restore begins are recorded and give exit 73 |
| Build (2026-12-15) | Codex, tests first; rig: 508 passed, 5 skipped; ruff clean. Claude's read found: no test runs the `--split test` path end to end; the test path was unspecified (now section 8); the development evidence consequence (now section 9) |
| Outside code review 1 | r35 Gemini Neon: COMMIT AFTER FIXES, 4 HIGH, 4 MEDIUM, 6 LOW (`reviews/2026-11-27-six-fixes/r35-neon-code-task23-wrapper.md`). It found no way past gate checks 1 to 6 |
| r35 HIGH 1, the 200-question path untested and thin | accepted: fix F1 (directory, resumed marking, evidence paths, fit and output-limit recorded, B5 reduction stated, six end-to-end offline tests) |
| r35 HIGH 2, 5-second stop timeout breaks the restore retry | accepted: fix F2 |
| r35 HIGH 3, `--expand-environment=no` unverified | checked on the rig: systemd 255 accepts it and passes `$HOME` through unexpanded; kept; the opt-in live test now uses the same flags (F3) |
| r35 HIGH 4, argument parsing outside the code identity | accepted: parser back in `run.py`, explicit `--phase`/`--arms`/`--limit` refused with `--split test`, `supervisor_blob` recorded and `supervise.py` must be clean, but it stays out of the namespace so a supervisor fix does not void development evidence (F4) |
| r35 MEDIUM 5 to 8 | accepted: exit-status guard and a foreground fallback marker when the restore step dies (F5); surviving tray needs its child alive, orphan child cleared before a start (F6); only real Python invocations match (F7); test gaps in T9, T17, T20, T22 (F8) |
| r35 LOW 9 | taken with the round: command errors carry stderr (F9) |
| Fix round (one) | Codex, tests first, F1 to F9; rig: 541 passed, 5 skipped; ruff clean |
| Outside code review 2 (verification) | r36 Grok: every r35 fix LANDED; no regression found in the development phases; 2 HIGH, 3 MEDIUM, 3 LOW new; it could not run the tests (`reviews/2026-11-27-six-fixes/r36-grok-verify-task23-wrapper.md`) |
| r36 HIGH 1, a tray that appears mid-run passes on old log lines | refuted on the rig: with only pre-run lines `ready()` returned false; with new `device=cpu` lines it raised "degraded"; the read starts at the recorded position (T14) |
| r36 HIGH 2, weak retry when a real user unit owns the tray | not this machine's path (`voice-typer.service` and `voice-to-text.service` are inactive and disabled; the tray is session-owned); known limit |
| r36 MEDIUM 3, a failed unit makes the status poll raise | premise refuted on the rig: `systemctl --user show` on a failed unit exits 0, and the poll does not check the exit code; the real remainder (one poll slower than 5 seconds gives a false alarm) is a known limit |
| r36 MEDIUM 4 and 5, LOW 7 and 8 | known limits |
| r36 LOW 6, SIGKILL reported as 70 | refuted on the rig: the lookup gives 9, the exit code is 137, and the test that pins it passes |
| No third fix round | no confirmed HIGH after checking; the two-round cap holds |
| Declined | stopping a degraded (CPU or smaller-model) voice typing instance after a failed restore: left running on purpose |
| Live check (2026-12-15, 16:06 to 16:13 MST, rig, `83938fd`) | three supervised runs of `--phase smoke --limit 5`. Run 1 plain: exit 0, state `restored-verified`. Run 2, `kill -9` on the runner 7 s in: exit 137, unit "Failed with result 'signal'", state `restored-verified`. Run 3, `kill -9` on the foreground `supervise.py run` 7 s in: the unit kept running and ended by itself 21 s later with result success, state `restored-verified`. After each run: two voice typing processes with new PIDs, Colibri as found (inactive), no warnings, no restore-failure marker. A first try at run 2 tested nothing (the warm run finished in 31 s, before a 60 s kill timer, which was cancelled) and was repeated. Ryan's dictated sentence did not happen after runs 1 and 2 (he was leaving the rig); he dictated into the rig window about 19:38 MST, after the restore that ended the third development phase, and confirmed voice typing works. Taskmaster 23 set to done |
| Development phases again under the supervisor (2026-12-15, 16:13 to 17:43 MST, rig, `83938fd`) | one supervised run per phase: calibrate 34 min 50 s, select 22 min 51 s, time 31 min 34 s; each exit 0 with state `restored-verified`. `dev-decision.json` complete, mechanism `supervisor`, sha256 `574ed4ddbfd0c05075387f9d0611ba408f0e88833bba1555a0573d893ff2979a`. Models alone 39/46/46/47 of 50 (llama3.2, qwen3.5-abliterated 4B, qwen3 8b, gemma3 4B); base llama3.2 by the headroom rule; vote of three 47, vote of five 48, same-model committee 34, debate 36, mixed committee 42. No Holm-corrected improvement over a single model. Projection for the 200 test questions 8,550 s (upper bound). Evidence copied to `~/bench-official-2026-12-15`. Ryan's review of the decision file and his go for the test: pending |
| Test start 1, aborted (2026-12-16, 11:51:52 to 11:52:22 MST) | Ryan's go 11:50. Claude stopped the unit 30 s in: `colibri-hermes.service` (a second Colibri unit, added 2026-12-15, on by timer at 08:00) held 3,508 MiB of the GPU. `supervise.py` knows only the original Colibri unit, reported it inactive and did not stop this one; the development evidence was measured without it. Claude saw the process in the pre-flight and wrongly assumed the supervisor would stop it. Restore verified. 13 outcome lines had been written |
| Test start 2, refused (11:56:39) | with `colibri-hermes.service` stopped by hand (Ryan's OK), the runner refused to resume: "interrupted provider call has no terminal evidence; refusing to resample" (a pending record from the abort). Working as designed. Restore verified |
| Test run, fresh (12:17 to 14:47 MST, `83938fd`, decision `574ed4dd…2979a`) | Ryan chose "A": the partial folder was renamed `benchmarks/gsm8k/test-aborted-2026-12-16-1152` (kept, unread) and the 200 questions ran fresh with `colibri-hermes.service` stopped by hand; exit 0, `resumed: false`, state `restored-verified`, service started again after. About 13 test items were therefore asked a second time, by the same frozen code and decision. Of 200: base llama3.2 143, vote of three 157, vote of five 169, same-model committee 137, debate 134, mixed committee 179, best single (gemma3 4B) 177. Holm-corrected: vote of five beats the base alone (+13 points, p = 6.5e-05); no other comparison supported; mixed committee vs best single +1 point, not supported. Zero agent errors. Runner warnings: test prompts failed the context fit check (`fit_passed: false`); output-limit finishes above 5% (mixed committee "different approach" role 9.5%, best single 6.0%). Evidence copied to `~/bench-official-2026-12-16-test` |
| Test warnings read (2026-12-16, read-only, from the call and outcome logs) | Context fit: 3 of 3,800 calls trip the reserve rule (input + 1024 + 256 over the context; llama3.2 once, gemma3 4B twice); no call's prompt plus actual output went past its context. Output limit: questions with at least one cut-off call, and how many of those were scored wrong: best single (gemma3 4B) 12, 11 wrong (of its 23 wrong in all); mixed committee 21, 4 wrong (of 21); base alone 5, 5 wrong; same-model committee 5, 3; debate 8, 6. So the 1024-token output limit costs gemma3 alone up to 11 questions and the mixed committee up to 4; whether those would have been right with more room is not known. The one-point margin of the mixed committee over the best single model does not survive this; if anything the single model is the one held back |
| Known gap | `supervise.py` does not know `colibri-hermes.service`; until it does, that unit must be stopped by hand before a run. A code change, so it needs Ryan's OK and a review |
