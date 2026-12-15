# r35 — Gemini Neon, outside code review 1 of the Taskmaster 23 run wrapper build, 2026-12-15

Verdict: COMMIT AFTER FIXES (4 HIGH, 4 MEDIUM, 6 LOW). Dispositions are in the plan review trail.

# 1. PLAN ITEMS MISSING OR DONE DIFFERENTLY

## Sections 1 to 7
- **Section 1 — `systemd-run` flags and `_exec` signature**:
  - Plan: `systemd-run --user --collect --no-block --unit=evoharness-bench -p Type=exec -p TimeoutStartSec=120 -p TimeoutStopSec=330 [-p RuntimeMaxSec=<H hours>] -p ExecStartPre=... -p ExecStopPost=... <ExecStart>` and `supervise.py _exec -- <runner args>`.
  - Code (`benchmarks/supervise.py`, `unit_command`): adds `'--expand-environment=no', '--working-directory=' + str(Path.cwd())` and passes `'_exec', '--run-id', run_id, '--', *args` (where `_exec` ignores `args.run_id`). `--expand-environment=no` is also passed in `launch()`. **UNVERIFIED: could not run** whether systemd 255's `systemd-run` accepts `--expand-environment=no`.
- **Section 4 — Restore when a tray is already present**:
  - Plan: `Only what was running before is started again... Before starting voice typing: ask Ollama what is loaded... Verify readiness from the log... Bound: 90 seconds. One retry`.
  - Code (`benchmarks/supervise.py`, `recover`): adds `if trays: if not state['stop_verified'] and v['pid'] in trays: success = bool(children) or not v['whisper'] else: success = wait(system, system.now() + 90, partial(ready, system, v, v['inode'], v['size']))`. On a partial stop it skips log readiness entirely; on a mid-run tray it skips Ollama unload and retry.
- **Section 4 — Colibri restore predicate**:
  - Plan: `Colibri: systemctl --user start if it was active.`
  - Code (`benchmarks/supervise.py`, `recover`): `if state['colibri'] not in OFF:` — also restarts Colibri if its pre-run state was `deactivating`.
- **Section 6 — `RuntimeMaxUSec` check on development split**:
  - Plan: `2. systemctl --user show evoharness-bench.service reports ActiveState=active, the same InvocationID, a non-empty ExecStopPost, and a finite RuntimeMaxUSec` and `Under the supervisor the development split is admitted by checks 1 to 4`.
  - Code (`benchmarks/run.py`, `admission`): `if split == 'test' and (not re.fullmatch(...) ...)`. `RuntimeMaxUSec` is skipped for `dev` (necessary because Section 1 makes `--max-hours` optional for `dev`; Section 6's wording contradicts Section 1).
- **Section 8 (v3) — Disallowing development phases with `--split test`**:
  - Plan: `No --arms, --limit or development phase is accepted with --split test.`
  - Code (`benchmarks/supervise.py`, `runner_args`): `if args.split == 'test' and (args.phase not in ('smoke', 'time') or args.limit is not None or args.arms != 'A,B3,B5,C,D,E'):`. Explicitly allows `--phase smoke` and `--phase time` with `--split test`, and both silently execute the full test split.

## Tests T1 to T30
- **T9 (`test_t09_concurrent_restore`)**: Plan asks `two concurrent restores issue one start`; code calls `release.set()` right after `pool.submit(restore, rig)` without synchronizing thread 2 onto `flock`, so the two calls are not guaranteed to overlap.
- **T11 (`test_t11_launch_owner`)**: Plan asks `a real-unit owner is started with systemctl`; code tests the happy path only (`return` before retry path) and never tests real-unit retry or `stop` timeouts.
- **T17 (`test_t17_interference`)**: Plan asks `Services found running when the restore begins are recorded`; code plants only the Whisper child (`rig.procs[12]`), never a tray appearing mid-run, leaving `recover()`'s `if trays:` (`stop_verified=True`) branch untested.
- **T20 (`test_t20_exit_codes`)**: Plan asks `every row of the table in section 5`; code tests `supervise.result()` directly and omits `EXIT_CODE='killed'` (SIGKILL -> 137) and `foreground()`'s normal (no-signal) state-file read.
- **T22 (`test_t22_wait_after_signal`)**: Code runs with no `state.json` on disk, so it does not verify that `restore-failed` (70) beats `SIGTERM` (143) through `foreground()`, nor that a second signal arriving *after* `systemctl stop` was sent is ignored.
- **T29 (`test_t29_admission_records`)**: Plan asks `Admission is recorded for both splits`; code only runs `run.main` for `dev` (`smoke`) and only calls `run.admission('test', ...)` directly (where `decision_sha256` is still `None`). Recording of admission in `test/results.json` is never tested.
- **Opt-in live test (`test_live_stop_post_after_sigkill`)**: Does not invoke `unit_command()`, `--expand-environment=no`, or `supervise.py`, so it does not verify the generated `systemd-run` flags.

## r34 findings checklist
- **H1** (5-name runner env allowlist): LANDED (`supervise.py` `_exec`, T19).
- **H2** (`--collect`, result from state file, restored unit stopped+reset before each start, stop-failed exit 69): PARTIAL — `launch()` runs `stop` with `timeout=5` and suppresses `OSError`, so a hung unit taking >5s to stop breaks the retry reset.
- **H3** (`TimeoutStartSec`, `TimeoutStopSec`, `Type=exec`): LANDED (`unit_command`, T18).
- **H4** (3 log lines, inode+size offset, recorded model, liveness recheck): LANDED (`ready`, T12–T15), except bypassed on partial-stop `v['pid'] in trays` in `recover()`.
- **H5** (tray env from `/proc`, `.desktop` parsing, persistent failure marker): LANDED (`snapshot`, `desktop`, `restore`, T1, T2, T16), except marker is not written if `_restore` crashes/is killed while `status == 'restoring'`.
- **H6** (Ollama list, unload each, poll, never block): LANDED (`unload`, T10).
- **H7** (`run_id` check in restore and foreground): LANDED (`restore`, `result`, T7, T20).
- **M8** (unit-owned tray, orphan child, SIGKILL escalation): LANDED (`stop`, `recover`, T3, T4).
- **M9** (`--no-block`, latched signal, wait until unit gone, `start_new_session=True`): LANDED (`foreground`, `System.command`, T22).
- **M10** (gate properties, Colibri states, exact matching, attestation never admits test, admission recorded): PARTIAL — `RuntimeMaxUSec` skipped on `dev`; test-split admission recording in `results.json` untested; `scripts()` matches bare script name on non-python commands.
- **L12** (no fakes in production `--dry-run`): LANDED (`main`, T30).

---

# 2. WORK THE PLAN DID NOT ASK FOR

1. **Moving CLI argument parsing (`runner_args`) and gate primitives (`voice`, `colibri`, `properties`, `System`) out of `benchmarks/run.py` into `benchmarks/supervise.py`** — **RISK (HIGH)**. `code_identity()` hashes only `benchmarks/run.py` (`runner_blob`) and `src/evoharness`, NOT `benchmarks/supervise.py`. What gets measured and how the gate enforces isolation now partly lives outside `runner_blob`: `--parallel 1`, `--arms`, `--max-tokens` choices/defaults, `--split test` override refusal, `voice()` process matching, `colibri()`, `properties()`, and `System`. A committed edit to `benchmarks/supervise.py` can alter those rules or weaken the gate without changing `runner_blob` or invalidating `calibration.json` / `dev-decision.json` / cache namespaces. (Note: adding `allow_abbrev=False` in `runner_args` is itself a harmless improvement.)
2. **Pre-validating `--owner-approved-decision` hex regex in `supervise.py run`** — **Harmless** (fail-fast exit 64 before stopping services; minor edge: rejects uppercase hex, though `hexdigest()` is lowercase).
3. **`--expand-environment=no` and `--working-directory` on `systemd-run`** — **RISK (HIGH)** for `--expand-environment=no` (`UNVERIFIED: could not run` on systemd 255; if unrecognized, breaks launch and voice restore). `--working-directory` is harmless/helpful.
4. **Tightening `validate_decision()` to parse `bytes` and require `is True` on `complete`, `gpu_passed`, `cache_passed`, `owner_review_required`** — **Harmless / good hardening** (blocks string `"no"`/`"false"` passing truthiness checks).
5. **Splitting `load_tasks` into `load_tasks` + `development_tasks(rows, limit)` and single-read `task_bytes`** — **Harmless / improvement** (eliminates TOCTOU between loading tasks and hashing `tasks.jsonl`).
6. **Adding `services` to `calibration.json` and `dev-decision.json`, and suppressing the attended-session `finally:` stderr line when supervised** — **Harmless** (mutating `args.services = services` is untidy, not dangerous).
7. **Changing dev report headline from `'Development evidence only; test split is blocked.'` to `'Development evidence only.'` and titling test reports `# GSM8K test accuracy–cost table`** — **Harmless** (except `report()` still lacks the required B5-omission disclosure; see 3c).
8. **Adding the `if testing:` execution path in `benchmarks/run.py`** — **RISK (HIGH)**; unspecified in v2, untested, and has multiple defects against Parent Plan Section 7 (detailed in 3c).
9. **Weakening `test_local_gate_and_test_refusal` in `tests/test_benchmark.py`** — replaced `run.main(['--split', 'test'])` with `run.admission('test', False, ...)`. **Minor risk**: loses one CLI-level `--split test` refusal test.

---

# 3. BUGS

## (a) Dictation left off or degraded silently
1. **`launch()` `timeout=5` on `systemctl --user stop` breaks retry**: `control(system, action, unit, check=False)` inherits `System.command`'s default `timeout=5` inside `with suppress(OSError):`. If attempt 1 hangs (e.g., stuck in CUDA/PortAudio) and systemd takes >5s to stop `voice-typer-tray-restored.service`, `subprocess.run` raises `TimeoutExpired` -> `OSError` -> silently swallowed -> `reset-failed` runs on a `deactivating` unit -> `systemd-run --unit=voice-typer-tray-restored` fails with "already loaded". Retry fails immediately without ever starting attempt 2. Same `timeout=5` risk applies to `control(system, 'start', owner)` for real user units and `systemd-run` itself.
2. **`--expand-environment=no` on `systemd-run` (UNVERIFIED: could not run)**: Passed in both `unit_command()` and `launch()`. Not checked in "Facts checked on the rig" and not used in `test_live_stop_post_after_sigkill`. If systemd 255 rejects this flag, `launch()` fails on both attempts and dictation does not come back (and `supervise.py run` fails to start).
3. **`_restore` killed or crashing while `status == 'restoring'` leaves no persistent marker and no notification**: If `ExecStopPost=` hits `TimeoutStopSec=330`, hits an unhandled error (e.g., missing key in `state.json`), or is killed while `status == 'restoring'`, neither `last-restore-failed.json` nor `notify-send` runs. In an unattended run where the foreground process was already killed, dictation stays off with no alert and no persistent record.
4. **Partial stop assumes a `SIGTERM`'d tray is healthy**: In `recover()`, `if not state['stop_verified'] and v['pid'] in trays: success = bool(children) or not v['whisper']`. If `stop()` sent `SIGTERM` to a session tray and it closed its mic/audio loop but hung without exiting, `recover()` marks `restored-verified` without verifying dictation readiness or restarting it.
5. **Orphan Whisper child during restore**: If `v['tray']` was true before the run and an orphan `voice_typer_whisper.py` exists without a tray when `restore()` begins, `trays` is empty so `restore_voice()` launches a new tray without stopping the orphan. Two Whisper instances compete for the 8 GB GPU, and `all(voice(system))` in `ready()` can see the orphan even if the tray's own Whisper child died.
6. **Uncaught `TypeError` in `result()`**: If `state['EXIT_CODE'] == 'exited'` and `state['EXIT_STATUS']` is `None` or non-numeric (e.g., systemd failed before `ExecStart` ran), `int(status)` raises `TypeError`, which is not caught by `foreground()` (`except (OSError, KeyError, ValueError)`) or `main()`, exiting `1` instead of `70`/`69`.
7. **`scripts(argv)` false-positive kills**: `{os.path.basename(a) for a in argv} & {TRAY, CHILD}` matches any process with a bare filename argument equal to `voice_typer_tray.py` or `voice_typer_whisper.py` (e.g., `vim voice_typer_tray.py`, `grep voice_typer_tray.py ...`). If running alongside the real tray, `snapshot()` aborts with `multiple voice trays`; if the real tray is stopped, `stop()` kills the unrelated process and `snapshot()` treats it as the tray.
8. **`System.processes()` misses `PermissionError`**: Only `(FileNotFoundError, ProcessLookupError)` are caught; a `PermissionError` on `/proc/<pid>` aborts `voice()` inside `stop()`, `restore()`, or `admission()`.
9. **`shlex.join` for systemd `ExecStartPre=` / `ExecStopPost=`**: `shlex.join` uses POSIX shell quoting, not systemd unit syntax. It does not escape `%` to `%%` (systemd expands specifiers like `%u`/`%h`/`%i` in `Exec*=` properties) and does not escape backslashes per systemd rules (`UNVERIFIED: could not run` with paths containing `%`, `\`, or `'`).
10. **Mid-run tray skips `unload()`**: When `stop_verified=True` and a tray appears mid-run, `recover()` waits on `ready()` without unloading Ollama models first; if the tray is still loading Whisper, Ollama can push it onto CPU (though `ready()` will catch `device=cpu` and alert `restore-failed`).
11. **`System.command` discards `stderr`**: `raise OSError(f'{cmd[0]} failed or timed out')` drops `exc.stderr`, hiding the actual systemd error message in logs and warnings.

## (b) `--split test` admitted without a live supervisor or with services running
1. **No direct bypass of checks 1–6 in `admission()` / `approved_decision()` found**, given a truthful `System`: `INVOCATION_ID` + cgroup suffix `/evoharness-bench.service`, live `systemctl --user show` (`ActiveState=active`, matching `InvocationID`, non-empty `ExecStopPost`, finite `RuntimeMaxUSec`), state file `INVOCATION_ID` + `stopped-verified`, live `voice()` + `colibri()` recheck, `validate_decision(..., complete=True)` with strict `is True`, and SHA-256 over the exact parsed bytes of `dev-decision.json` all execute before any model/task work.
2. **Indirect weakness — gate code outside `code_identity()`**: Because `admission()` delegates `UNIT`, `properties()`, `state_path()`, `voice()`, `colibri()`, `OFF`, and `System` to `benchmarks/supervise.py` (outside `runner_blob`), modifying those helpers in `supervise.py` does not invalidate `runner_blob` or `dev-decision.json`.
3. **CLI leak in `runner_args`**: Passing `--split test --phase smoke` or `--split test --phase time` is admitted instead of rejected and runs the full test split.
4. **Cgroup parsing assumption**: `system.cgroup('self').strip().endswith('/' + unit)` assumes single-line cgroup v2 (`UNVERIFIED: could not run` on hybrid cgroup setups, though confirmed on the target rig's systemd 255 in "Facts checked").
5. **`RuntimeMaxUSec` format regex**: `r'(?:[0-9.]+(?:y|month|w|d|h|min|m?s|us|µs)? *)+'` (`UNVERIFIED: could not run` against every `format_timespan` output of systemd 255, e.g., plural units if any; rejects `infinity`, empty, `0`, and `UINT64_MAX`).

## (c) 200-question test run measuring something different from development
1. **Missing `directory.mkdir(parents=True, exist_ok=True)` in `if testing:` (`UNVERIFIED: could not run`)**: `directory = args.output / 'test'` is passed straight to `Runner(...)` and `report(...)`. Both `smoke` and `replay` explicitly call `.mkdir(parents=True, exist_ok=True)` before `report()`; if `Runner.__init__` does not create `self.directory`, `--split test` crashes immediately.
2. **B5-removed report behavior unverified and disclosure missing (`UNVERIFIED: could not run`)**: When `projection['vote_arm'] == 'B3'`, `arms.remove('B5')` drops `'B5'` from `rows` and `r.summaries`. `comparisons()` is not pasted, so it is **UNVERIFIED: could not run** whether `comparisons()` / `report()` crashes with `KeyError('B5')` or switches comparisons to `B3`. In the pasted `report()` header (lines 651–670), there is no statement disclosing the B5→B3 reduction as required by Parent Plan Section 7 (`If B5 is removed, the final report omits comparisons against B5 and uses B3, with the change stated`).
3. **Interrupted test run silently produces invalid wall times on retry**: `if testing:` constructs `Runner(..., phase='test')` with `replay_only=False` and never checks `s['fresh']` (unlike dev `time`, which raises `ValueError('resumed/replayed wall time cannot establish continuous feasibility')`). A second invocation after a crash/timeout reuses saved `outcomes` and response caches from `args.output / 'test'`, records ~0s for previously completed questions/arms alongside live times for remaining ones, and writes `results.json` as an approved test split with exit 0 and no warning.
4. **Missing post-execution `validate_fit` and evidence-path recording**: Dev `time` runs `validate_fit(r, raw.max_tokens)` and records `records`, `gpu`, and `node-hits` paths. `if testing:` does neither. While test should not discard/recalibrate mid-test, not checking or recording prompt-fit / output-limit diagnostics and omitting `records`/`gpu`/`node-hits` paths weakens test evidence parity with dev.
5. **Arm `A` and `A-best` execution**: Arm `A` runs cleanly through `r.execute(arms, selection['base'])` -> `graph_arm('A', base)` (`BASES['A']=0`), and `r.graph_arm('A-best', selection['best'])` is valid (`'A-best'` is mapped to `'solo'` in `arm_spec` and `500` in `BASES`).
6. **Cache isolation**: `namespace(..., split='test')` hashes `split='test'` and writes under `args.output / 'test'` with `phase='test'`. Test cannot reuse a development cache or dev outcomes, and development cannot reuse a test cache or test outcomes.

## (d) Tests that would still pass with the code wrong
- **`if testing:` is executed by ZERO tests.** No test in `tests/test_supervise.py` or `tests/test_benchmark.py` runs `run.main` with `--split test`.
- **T1**: Solid (verifies atomic replace, 0600, all snapshot fields before first stop).
- **T2**: Solid for quoted args, `%U`/`%f`, `Path=`.
- **T3**: Solid for stop order and unit-vs-signal dispatch.
- **T4**: Solid for orphan child SIGTERM -> SIGKILL escalation.
- **T5**: **Weak** — tests `'mention ' + TRAY`, not bare `['grep', TRAY]`, so `scripts()` matching non-python processes passes.
- **T6**: **Weak** — pins `restore(rig) == 0` on a `SIGTERM`'d tray without readiness verification.
- **T7**: Solid.
- **T8**: Solid (minor: does not test Colibri-only without voice typing).
- **T9**: **Weak** — calls `release.set()` immediately after `pool.submit(restore, rig)` without waiting for thread 2 to enter `restore()`, so a broken lock can still pass.
- **T10**: Solid (`times == [1]` proves wait before tray launch; note `rig.starts()[-1]` is Colibri, not tray).
- **T11**: **Weak** — ignores `timeout` on `rig.command` (hiding the `timeout=5` retry stop bug), skips real-unit retry path, and accepts any `systemd-run` flag (hiding `--expand-environment=no`).
- **T12–T16**: Solid.
- **T17**: **Weak** — plants only Whisper child `12`, never a mid-run tray; `recover()`'s mid-run `if trays:` path is untested.
- **T18**: **Weak** — parses `shlex.join` output with `shlex.split`, never testing systemd quoting or `--expand-environment=no` validity.
- **T19**: Solid.
- **T20**: **Weak** — calls `supervise.result()` directly; never tests `EXIT_CODE='killed'` (SIGKILL -> 137), `EXIT_STATUS=None` (`TypeError`), or normal `foreground()` completion.
- **T21**: Solid.
- **T22**: **Weak** — runs with no `state.json`, so `foreground()` hits `FileNotFoundError`; never tests `restore-failed` (70) overriding `SIGTERM` (143) through `foreground()`, nor a second signal arriving after `stop` was sent.
- **T23–T28**: Solid (T28's mid-parse file swap cleanly pins hashing the parsed bytes).
- **T29**: **Fails its contract** — never executes `run.main` with `--split test`, so admission recording in `test/results.json` (including `decision_sha256`) is untested.
- **T30**: Solid.

---

# 4. VERDICT: COMMIT AFTER FIXES

1. **[HIGH] Test and harden the `if testing:` path (`benchmarks/run.py`, `tests/test_benchmark.py`)**: Add `directory.mkdir(parents=True, exist_ok=True)` before `Runner(directory, ...)`; check `all(s['fresh'] for s in r.summaries.values())` (either fail loud or mark resumed wall times explicitly in `metadata` and `report()` headline so partial timings cannot pass as fresh test wall times); record `records`, `gpu`, `node-hits`, and `role_limits` in test `metadata`; verify `comparisons()`/`report()` handle omitted `'B5'` and emit an explicit B5→B3 reduction line in `report()` when `projection['vote_arm'] == 'B3'`; add end-to-end offline tests running `run.main(['--split', 'test', ...], system=supervisor)` for (i) 200-question B5 + `a_best=True`, (ii) `vote_arm='B3'` + `test_count=150`, (iii) `stop_for_owner=True` refusal, (iv) resumed/second invocation behavior, and (v) verifying `test/results.json` records `metadata['services']` with `decision_sha256` (fixing T29).

2. **[HIGH] Fix `launch()` timeouts so retry actually stops a hung restored unit (`benchmarks/supervise.py`)**: In `launch()`, pass explicit timeouts — `control(system, 'stop', unit, check=False, timeout=30)`, `control(system, 'reset-failed', unit, check=False, timeout=10)`, `control(system, 'start', owner, timeout=20)`, and `timeout=20` on `systemd-run` — and add `-p TimeoutStopSec=15` to the restored transient unit so a hung Whisper child is SIGKILLed within the `stop` timeout instead of staying `deactivating` and breaking the retry with "already loaded". Add a unit test asserting `stop` timeout >= 20 and testing real-unit retry in T11.

3. **[HIGH] Verify or remove `--expand-environment=no` on `systemd-run` (`benchmarks/supervise.py`, `tests/test_supervise.py`)**: **UNVERIFIED: could not run** — check on the rig's systemd 255 whether `systemd-run --user --expand-environment=no` is supported; if not, remove it from `unit_command()` and `launch()` (for `ExecStart`, `systemd-run` passes argv via D-Bus without shell expansion; if `$` expansion in `v['command']` is a concern, verify on systemd 255 with a probe unit). Update `test_live_stop_post_after_sigkill` to execute `unit_command()` (or the exact same `systemd-run` flags) so the opt-in live test validates the real command line.

4. **[HIGH] Keep runner CLI/validation inside `code_identity()` and reject all explicit phases/overrides on `--split test` (`benchmarks/run.py`, `benchmarks/supervise.py`)**: Either keep `runner_args` in `benchmarks/run.py` (or include `benchmarks/supervise.py` in `code_identity()` so any edit to CLI defaults or gate primitives invalidates `runner_blob` and stale development evidence). In `runner_args`, default `--phase` and `--arms` to `None`, reject `args.phase is not None or args.arms is not None or args.limit is not None` whenever `args.split == 'test'`, and resolve defaults (`'smoke'`, `'A,B3,B5,C,D,E'`) only for `dev`, so `--split test --phase smoke` and `--split test --phase time` are refused instead of running the full test split.

5. **[MEDIUM] Guard `result()` against non-numeric `EXIT_STATUS` and handle `_restore` failure/crash visibility (`benchmarks/supervise.py`)**: In `result()`, check `if state.get('EXIT_CODE') != 'exited' or not str(state.get('EXIT_STATUS', '')).isdecimal():` before `int(status)` (returning `128 + getattr(signal, 'SIG' + str(status), 0)` when killed, or `70` if `EXIT_CODE`/`EXIT_STATUS` are missing). In `foreground()`, when `result()` returns `70` (e.g., `_restore` crashed/was killed leaving `status == 'restoring'` without writing the marker), write the persistent marker (if absent for this `run_id`) and attempt `notify-send` as a fallback so an interrupted restore is not silent.

6. **[MEDIUM] Tighten `recover()` for partial stops and orphan Whisper processes (`benchmarks/supervise.py`)**: In `recover()`, do not treat a tray that already received `SIGTERM` (`not state['stop_verified'] and v['pid'] in trays`) as verified without checking readiness (or restarting it if its Whisper child died or readiness is unconfirmed). In `restore_voice()`, stop any lingering orphan `voice_typer_whisper.py` before launching the tray so a stale child cannot compete for the GPU or satisfy `all(voice(system))` falsely.

7. **[MEDIUM] Prevent `scripts()` from matching non-Python processes (`benchmarks/supervise.py`, `tests/test_supervise.py`)**: Require `argv` to look like a Python invocation (e.g., `len(argv) >= 2` and `os.path.basename(argv[0]).startswith('python')`) or match only script paths executed directly, so `vim voice_typer_tray.py` or `grep voice_typer_tray.py` is never killed or mistaken for the tray. Add `['grep', TRAY]` and `['vim', CHILD]` cases to T5.

8. **[MEDIUM] Fix test gaps in T9, T17, T20, and T22 (`tests/test_supervise.py`)**: In T9, synchronize thread 2 up to `restore()` entry (e.g., hook `path.open` to signal an event before `flock`) before calling `release.set()`; in T17, add a mid-run tray case; in T20, add `EXIT_CODE='killed', EXIT_STATUS='KILL'` (-> 137) and `EXIT_STATUS=None`; in T22, seed `state.json` and test both `restored-verified` (-> 143) and `restore-failed` (-> 70) through `foreground()`, with a second signal arriving on poll 2 after `stop` was sent.

9. **[LOW]** Include `exc.stderr.strip()` (truncated) in `System.command`'s `OSError` message so launch/stop failures show the systemd reason.
10. **[LOW]** Escape `%` as `%%` in `unit_command()`'s `ExecStartPre=`/`ExecStopPost=` strings so systemd specifier expansion cannot corrupt paths containing `%`.
11. **[LOW]** In `recover()`, restart Colibri only when `state['colibri'] in ('active', 'activating', 'reloading')` rather than `not in OFF` (which restarts a `deactivating` service).
12. **[LOW]** In `snapshot()`, skip reading `.desktop` when `owner in OWNERS` (`voice-typer.service`/`voice-to-text.service`), since `launch()` starts those via `systemctl` without using `command`/`cwd`/`env`.
13. **[LOW]** Catch `PermissionError` alongside `(FileNotFoundError, ProcessLookupError)` in `System.processes()`.
14. **[LOW]** Drop the unused `--run-id` argument from `_exec` and update Plan Section 6 to state explicitly that `RuntimeMaxUSec` is required for `test` only (matching Section 1).
