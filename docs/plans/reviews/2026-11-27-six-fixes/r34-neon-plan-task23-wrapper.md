# r34 — Gemini Neon, outside plan review of the Taskmaster 23 run wrapper plan (v1), 2026-12-15

Verdict: NO-GO (7 HIGH, 4 MEDIUM, 1 LOW). Dispositions are in the plan's review trail.

## 1. Drift

1. **Two modes collapsed to one (flagged pending, with ripple effects)**
   - Source (Task 23 Description & #4; r11 #4): `"Run wrapper that pauses Colibri (all modes) and dictation (overnight mode only) during benchmark runs"` / `"Both modes must ensure Colibri is stopped; only overnight may stop dictation."`
   - Plan (Owner decision pending): `"One mode only: Colibri and voice typing both stop... If Ryan wants the daytime mode kept, add --keep-dictation (Colibri still stops) and tests for it."`
   - Impact of dropping daytime mode: Dropping it does **not** break `--split test` or the 200-question run (which require dictation off), and matches `benchmarks/run.py`'s existing `--attended-services-stopped` assumption. It only removes running smoke/dev phases while dictating. Conversely, **keeping** daytime mode via `--keep-dictation` *does* break the current plan: `state.json` has no mode field, Runner Gate check 4 unconditionally requires `"no voice typing process"`, and `--split test` is not specified to refuse `--keep-dictation`.

2. **Restore through original owner weakened for Cinnamon autostart**
   - Source (Task 23 #3; r11 #3): `"Restore through the original owner (systemd unit via systemctl, Cinnamon autostart via its launcher)"` / `"Active systemd units are stopped but replaced with manually launched scripts... restore through the original owner."`
   - Plan (Section 4 & KNOWN LIMITS): `"Start the exact Exec= line from the autostart .desktop file, in the recorded working directory, as its own transient user unit (voice-typer-tray-restored.service)"` / `"After a restore the tray is owned by a transient systemd unit until the next login, not by the Cinnamon session."`
   - Also omits `voice-typer.service` / `voice-to-text.service` entirely, whereas Task 23 explicitly lists `"inactive voice-typer.service / voice-to-text.service units"` and r11 #3 requires checking systemd ownership before stopping/restoring so an active unit is never `pkill`ed and replaced by a manual/transient launch.

3. **Readiness check drops `Microphone stream started`**
   - Source (Task 23 #3; r11 #3): `"verify readiness (Whisper loaded, dictation working, not just pgrep)"` / `"Tray pgrep proves neither Whisper readiness nor working dictation."`
   - Plan (Facts vs Section 4): Facts states voice typing logs `"faster-whisper loaded (model=distil-large-v3 device=cuda ...), then Ready. Alt to push-to-talk., then Microphone stream started."` Section 4 drops the third line: `"the log shows, after the restart time, faster-whisper loaded with the configured model name and device=cuda, then Ready.."`

4. **Runner gate adds `--owner-approved-decision <sha256>` and drops dev admission recording**
   - Source (Parent Section 7 & Amendment C2): Section 7: `"Record which mechanism admitted execution."` C2: `"No --wrapper-active flag and no marker file... Task 23 defines how a live supervisor identifies itself to the runner and adds that check, with tests for a stale marker and a dead supervisor. The test split also needs a complete, matching dev-decision.json."`
   - Plan (Section 6): Adds `--owner-approved-decision <sha256>` (`"Claude passes it only after Ryan says go for that decision file"`), which is not in C2 or Task 23 and provides no real authorization boundary since any script can hash `dev-decision.json`. Section 6 also specifies recording admission metadata for `--split test`, but does not specify recording whether `--split dev` was admitted by the supervisor vs `--attended-services-stopped`.

5. **Dirty checkout check added in exit-code table only**
   - Source: Not in Task 23, r11, or C2 (was in `~/bench-dev-official.sh` for dev runs).
   - Plan (Section 5 table): `"refused before stopping anything (unit exists, bad arguments, dirty checkout for --split test) | 64"`. Never defined in Design Sections 1–6 and has no test.

6. **Signal-handling requirement weakened in tests**
   - Source (Task 23 #2; r11 #2): `"wait for and terminate the benchmark child, cleanup runs once (no double restore on TERM then EXIT), tests that fail on continuing benchmarks and duplicate launches."`
   - Plan (Section 5 & T13): Delegates child termination to `systemctl --user stop`, and T13 only asserts `"unit stop issued once, restore not issued by the foreground process"` — neither verifying that the foreground waits for termination/restore nor failing on a continuing benchmark.

---

## 2. Failure Hunt

### (a) Dictation does not come back, or comes back degraded, and nobody is told

1. **Fixed transient unit name `voice-typer-tray-restored.service` collides on retry and on run 2.**
   - Sequence: Attempt 1 starts `voice-typer-tray-restored.service`. Whisper loads on CPU or hangs and misses readiness. `_restore` triggers its retry (`systemd-run --user --unit=voice-typer-tray-restored.service ...`) without stopping/resetting the existing unit → `systemd-run` immediately fails (`Unit already exists`). Same failure happens on Run 2 if Run 1's restored unit exited non-zero on stop and stayed in `failed` state because `--collect` / `reset-failed` was not used.

2. **`TimeoutStopSec` kills `ExecStopPost=` mid-restore before retry or `notify-send`.**
   - Sequence: `evoharness-bench.service` does not set `TimeoutStopSec=`. Default is 90s (or lower if overridden in systemd user config). `bench-dev-official.sh` already needed 25s for a single healthy startup. Ollama unload + attempt 1 timeout + stop + attempt 2 easily exceeds 90s. Systemd SIGTERMs/SIGKILLs `supervise.py _restore` mid-wait. `state.json` stays at `restoring`; `notify-send` never runs; dictation is dead or on CPU.

3. **Missing tray session environment (audio/desktop) causes silent audio/tray failure.**
   - Sequence: `~/voice-stop.sh` explicitly saved 12 vars from `/proc/$tray/environ` (`DISPLAY`, `XAUTHORITY`, `DBUS_SESSION_BUS_ADDRESS`, `XDG_RUNTIME_DIR`, `XDG_SESSION_TYPE`, `WAYLAND_DISPLAY`, `HOME`, `USER`, `PATH`, `LANG`, `XDG_CURRENT_DESKTOP`, `PULSE_SERVER`). The plan drops env capture and assumes `systemd --user` carries what's needed (Facts only verified 4 vars). `voice-typer-tray-restored.service` starts without `PULSE_SERVER` / `XDG_CURRENT_DESKTOP` / `XDG_SESSION_TYPE` / `LANG`. Whisper loads on CUDA and logs `Ready.`, then fails to open the microphone or render the tray icon. Because Section 4 dropped `Microphone stream started`, `_restore` marks `restored-verified` and tells nobody.

4. **Ollama still holds GPU VRAM when Whisper starts (or Ollama is down).**
   - Sequence A: Runner is SIGKILLed or hits `RuntimeMaxSec=` mid-generation. Ollama is still finishing an in-flight inference or releasing VRAM asynchronously. `_restore` sends `keep_alive: 0` (note: Ollama has no single "unload all" call; you must query `GET /api/ps` and unload each model, accounting for `/api/generate` vs `/api/embed`) and immediately launches Whisper without verifying `/api/ps` is empty or GPU memory is free. Whisper hits CUDA OOM on the 8 GB GPU and falls back to CPU or crashes.
   - Sequence B: Ollama crashed or was stopped before `_restore`. Unhandled connection error aborts `_restore` before starting dictation even though VRAM is free.

5. **Log-based readiness check breaks on format, truncation/rotation, midnight rollover, or post-Ready crash.**
   - Sequence A: `voice_typer.log` either has no timestamps (none are shown in Facts) or `HH:MM:SS` without dates. Overnight run crosses midnight → naive "after restart time" comparison fails.
   - Sequence B: `voice_typer_tray.py` truncates or rotates `voice_typer.log` on startup. If `_restore` tracks byte offset without checking inode/truncation, it seeks past EOF and falsely fails every restore.
   - Sequence C: Configured model name has no defined source; if hardcoded and Ryan changes models, restore fails forever. If `voice_typer_whisper.py` prints `Ready.` and immediately dies on mic init, checking PIDs before the log wait misses the death.

6. **Stale `state.json` from Run 1 corrupts Run 2's restore.**
   - Sequence: Run 1 finishes with `state.json` at `status: "restored-verified"` (or `restore-failed` with Colibri active). Run 2 starts; `ExecStartPre=supervise.py _stop` crashes or hits `TimeoutStartSec` *before* writing the new `state.json`. Systemd still runs `ExecStopPost=supervise.py _restore` (Probe B). `_restore` reads Run 1's `state.json` without verifying `invocation_id`: if Run 1 was `restored-verified`, `_restore` exits 0 as a no-op; if Run 1 was `restore-failed`, `_restore` starts Run 1's services.

7. **Logout mid-run (with lingering ON) or desktop notification loss.**
   - Sequence: Because lingering is enabled, logging out leaves `evoharness-bench.service` running. When it finishes while logged out, `ExecStopPost=` launches the tray against a dead X11 `DISPLAY` → fails; `notify-send` fails because no notification daemon is running. Even when logged in overnight, a `notify-send` banner is ephemeral/missed if the desktop session restarts, screen locks, or machine reboots (wiping `$XDG_RUNTIME_DIR/evoharness-bench/state.json`).

8. **`systemd-run --wait` / `--collect` / `failed` unit lifecycle breaks exit-code reporting and blocks future runs.**
   - Sequence A (with `--collect`): Unit completes with runner exit 0 and `_restore` failed (or runner exit 2 and `_restore` ok). Systemd garbage-collects the unit immediately; `systemctl --user show` returns empty/default `ExecMainStatus=0`, so `supervise.py run` cannot read the runner's exit code.
   - Sequence B (without `--collect`): Run 1 fails → `evoharness-bench.service` remains loaded in `ActiveState=failed`. Run 2 checks if the unit exists → refuses with exit 64 forever until manual `reset-failed`.
   - Sequence C (`ExecStartPre=` fails): Runner never ran, `_restore` succeeds — Section 5 has no exit code for this case; `ExecMainStatus` is 0/unset, risking exit 0 on a run that never executed.

9. **Unverified `.desktop` `Exec=` parsing & partial stop leaving wedged Whisper.**
   - Sequence: `.desktop` `Exec=` contains quotes, `Path=`, or `%` field codes; naive splitting fails to launch. Or during `_stop`, `voice_typer_tray.py` exits on SIGTERM while `voice_typer_whisper.py` wedges in CUDA/audio and ignores SIGTERM (`_stop` has no SIGKILL escalation). `_stop` exits non-zero; `_restore` then starts a new tray while the wedged Whisper still holds VRAM.

### (b) Runner accepts `--split test` without a live supervisor, or with services not really stopped

1. **`env -i PATH HOME` in `ExecStart=` breaks Gate Checks 1, 2, and 3 on every real run.**
   - Sequence: `ExecStart=` invokes `env -i PATH=... HOME=... benchmarks/run.py ...`. That strips `INVOCATION_ID` (Check 1 fails), `XDG_RUNTIME_DIR` (Check 3 cannot locate `$XDG_RUNTIME_DIR/evoharness-bench/state.json`), and `DBUS_SESSION_BUS_ADDRESS` (Check 2's `systemctl --user show` cannot talk to the user bus). Attempting to work around this ad-hoc during coding risks either dropping `env -i` (leaking API keys to LiteLLM) or weakening the gate.

2. **Gate Check 2 fails under `Type=oneshot` and doesn't verify `ExecStopPost` or `RuntimeMaxUSec`.**
   - Sequence: Plan never pins `Type=simple` on the transient unit (`Type=oneshot` reports `ActiveState=activating` during `ExecStart=`, failing Check 2). Conversely, Check 2 does not inspect `ExecStopPost` or `RuntimeMaxUSec` on `evoharness-bench.service`, even though Section 1 says `RuntimeMaxSec=` is required for `--split test`. A unit started without `RuntimeMaxSec=` or without `_restore` still passes Check 2.

3. **Colibri `deactivating` / `activating` treated as inactive, and unsafe process matching.**
   - Sequence A: Gate Check 4 runs `systemctl --user is-active colibri-server.service`. `is-active` returns exit code 3 for `deactivating` and `activating` as well as `inactive`. A still-stopping or restarting Colibri passes Check 4.
   - Sequence B: `voice-typer.service` or `voice-to-text.service` is active; `_stop` kills processes directly instead of stopping the unit; systemd respawns Whisper right after Check 4 passes.
   - Sequence C: Checking `comm` misses Python scripts (`python3`); checking naive `cmdline` substring false-positives on `run.py` arguments or `stuck_key_watch.py`; and `stuck_key_watch.py` was never verified not to respawn `voice_typer_tray.py` on keypress.

4. **New graphical login mid-run starts Cinnamon autostart during `--split test`.**
   - Sequence: Benchmark runs overnight; Ryan (or an auto-login/session restart) logs into Cinnamon mid-run. Cinnamon executes `~/.config/autostart/voice-typer-tray.desktop`, loading Whisper onto the GPU mid-benchmark. Gate Check 4 only runs at startup.

5. **`--attended-services-stopped` + `--split test` interaction and `dev-decision.json` TOCTOU.**
   - Sequence: `benchmarks/run.py` keeps `--attended-services-stopped` for dev runs. Plan doesn't explicitly enforce that passing `--attended-services-stopped` with `--split test` can never bypass Checks 1–6, nor that Check 6 hashes the exact bytes validated by the `dev-decision.json` loader.

6. **Foreground signal race leaves benchmark running unattended.**
   - Sequence: User hits `Ctrl-C` (SIGINT) while `supervise.py run` is launching `systemd-run --wait`. SIGINT hits both processes in the terminal process group; `systemd-run --wait` exits immediately without stopping the unit. If `supervise.py` calls `systemctl --user stop` before the unit finished registering, or a second `Ctrl-C` interrupts waiting for restore, the unit either keeps running or `supervise.py` exits before restore completes.

---

## 3. Tests Audit (T1–T20)

### Tests that pass even when code is broken in a way that matters
- **T1**: Passes if `state.json` omits tray session env vars (`PULSE_SERVER`, `XDG_CURRENT_DESKTOP`, etc.) and `.desktop` working-dir/quoting metadata.
- **T2**: Passes if tray and Whisper are SIGTERMed back-to-back without waiting for tray exit (allowing respawn), if `voice-typer.service` / `voice-to-text.service` is `pkill`ed instead of stopped via `systemctl`, or if an orphaned `voice_typer_whisper.py` (no tray running) is skipped.
- **T5**: Passes if `_restore` reads a stale `state.json` from a *previous* invocation with `status: "restored-verified"` and silently no-ops instead of validating `invocation_id`.
- **T6**: Passes if `_restore` fires `keep_alive: 0` without discovering loaded models via `/api/ps`, without verifying unload/free VRAM before starting Whisper, or if Ollama being unreachable crashes `_restore`.
- **T7**: Passes when `Microphone stream started` is missing (audio dead), when Whisper dies right after `Ready.`, or when the retry fails to stop/reset `voice-typer-tray-restored.service` first.
- **T8**: Passes with a hardcoded model name instead of reading the configured model, and passes if a degraded CPU process is left running after `restore-failed`.
- **T9**: Passes with synthetic timestamped fake logs even if real `voice_typer.log` has no timestamps, crosses midnight, or truncates/rotates on restart.
- **T10 / T11**: Pass with mocked `systemd-run` even when `--collect` erases `ExecMainStatus`, when `_stop` fails and runner never ran, or when `_restore` dies mid-flight leaving `status: "restoring"` (not `restore-failed`).
- **T12**: Passes even when a leftover `failed` unit from a prior crashed run permanently locks out future runs with exit 64.
- **T13**: Passes even if the foreground exits immediately without waiting for child termination and restore completion, or if a second signal aborts shutdown.
- **T14**: Passes with a mocked environment dict even though real `ExecStart=` runs `env -i` and strips `INVOCATION_ID`, `XDG_RUNTIME_DIR`, and `DBUS_SESSION_BUS_ADDRESS`.
- **T17**: Passes if Colibri is `active` or `deactivating` at recheck (only tests voice typing), or if `voice_typer_whisper.py` is running without the tray.
- **T18**: Passes even if `--split test --attended-services-stopped` bypasses supervisor checks or if `dev-decision.json` is invalid/stale while its hash matches.

### Failures from Part 2 with no test at all
- `ExecStart=` credential-free env preserving `INVOCATION_ID`, `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS` while stripping API keys.
- `TimeoutStopSec=` and `TimeoutStartSec=` present on the generated unit; `_restore` crash/timeout leaving `status: "restoring"` still returning exit 70.
- Retry stopping/resetting `voice-typer-tray-restored.service` before attempt 2; leftover `failed` `evoharness-bench.service` or `voice-typer-tray-restored.service` from a prior run.
- `Microphone stream started` required for readiness; log truncation/rotation on restart; midnight boundary.
- Tray desktop/audio environment captured from `/proc/<pid>/environ` and passed to restored transient unit; `.desktop` `Exec=` quoting/field codes.
- Active `voice-typer.service` / `voice-to-text.service` stopped and restored via `systemctl --user`; orphaned `voice_typer_whisper.py` stopped when tray is absent; SIGKILL escalation on wedged Whisper.
- Stale `state.json` from Run 1 when Run 2's `_stop` fails before writing.
- `--max-hours` required for `--split test`, set as `RuntimeMaxSec=`, and checked (with `ExecStopPost` and `Type=simple`) by the runner gate.
- Colibri `active` or `deactivating` refused by runner gate; `--split test --attended-services-stopped` refused without supervisor; `--split dev` under supervisor admitted and admission mechanism recorded.
- Dirty checkout check for `--split test` (if kept).
- Repeated INT/TERM/HUP signals to foreground process while waiting for restore; `_stop` failure exit code.

---

## 4. Cut List

1. **`--owner-approved-decision <sha256>` flag on `benchmarks/run.py` (Section 6 check 6, T18)**: Not required by Amendment C2 or Task 23; any caller can compute `sha256sum dev-decision.json`, so it adds CLI/code surface without enforcing owner consent. If an owner-approval record is wanted, put it in `dev-decision.json` (which `run.py` already validates) rather than a pass-through CLI hash.
2. **Dirty checkout check in `supervise.py` (Section 5 table)**: Belongs in `benchmarks/run.py` (which already computes `code_identity()`), not duplicated half-specified inside the service supervisor.
3. **Fake process table / fake log / fake clock wired into production `--dry-run` (Section 7)**: Keep fakes strictly in `tests/test_supervise.py`. Production `--dry-run` only needs to validate arguments, inspect current state read-only, and print the resolved `systemd-run` command/unit properties.
4. **Daytime mode (`--keep-dictation`)**: Confirm cutting it (matching Claude's recommendation). Measuring an 8 GB GPU benchmark with Whisper loaded invalidates results anyway, and cutting it eliminates mode branching across state, gate, and tests.

---

## 5. Verdict and Findings

**Verdict: NO-GO**

1. **HIGH — `ExecStart=` `env -i` strips the variables required by Runner Gate Checks 1–3.** Running `benchmarks/run.py` under `env -i PATH=... HOME=...` removes `INVOCATION_ID`, `XDG_RUNTIME_DIR`, and `DBUS_SESSION_BUS_ADDRESS`, causing Checks 1, 2, and 3 to fail on every real run. Change Section 1 to explicitly pass only the non-secret runtime allowlist (`PATH`, `HOME`, `INVOCATION_ID`, `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS`) inside `env -i`, confirm zero credentials/API keys survive, and add a test verifying the exact `ExecStart=` command passes the gate with no leaked env vars.

2. **HIGH — Transient unit lifecycle (`--collect`, `failed` units, fixed name collisions, and exit-code retrieval) is broken (`UNVERIFIED: could not run`).** Without `--collect` or explicit `reset-failed`, a failed `evoharness-bench.service` permanently causes Run 2 to exit 64, and a running or `failed` `voice-typer-tray-restored.service` causes restore retry (and Run 2's restore) to fail with unit-already-exists; with `--collect`, `systemd-run --wait` deletes unit properties before `supervise.py run` can read `ExecMainStatus`. Change Sections 1, 4, and 5 to: (a) before launching `evoharness-bench.service`, allow `reset-failed` ONLY when `ActiveState=failed` (refuse `active`/`activating`/`deactivating`/`reloading` with 64, and map systemd's atomic unit-exists race error to 64); (b) stop and `reset-failed` `voice-typer-tray-restored.service` before every start/retry (or use `--collect` + stop-before-retry); (c) capture the runner's exit code deterministically (e.g., query `ExecMainStatus`/`ExecMainCode`/`Result` before `reset-failed`, without `--collect`, or record runner exit code in a wrapper/state file) and define the exit code when `ExecStartPre=` fails before the runner starts.

3. **HIGH — `TimeoutStopSec=` and `TimeoutStartSec=` are unset, allowing systemd to kill `_restore` mid-run (`UNVERIFIED: could not run`).** Unload + two Whisper startup/readiness attempts can exceed systemd's default `TimeoutStopSec` (90s, or shorter if overridden in user config), SIGKILLing `_restore` before it retries, updates `state.json`, or sends a notification. Change Section 1 to set explicit `TimeoutStartSec=` (e.g., 60s) and `TimeoutStopSec=` (strictly larger than Ollama unload timeout + 2 × readiness timeout + cleanup margin, e.g., 240s), explicitly pin `Type=simple`, and add tests checking those properties are passed to `systemd-run`.

4. **HIGH — Readiness check drops `Microphone stream started` and leaves log tracking and model config unspecified.** Dropping `Microphone stream started` lets broken audio/PipeWire pass as `restored-verified`, and timestamp-based "after restart time" fails when logs lack full ISO timestamps, cross midnight, or truncate/rotate on tray start. Change Section 4 to: require `faster-whisper loaded` (exact configured model + `device=cuda`), `Ready.`, AND `Microphone stream started`; specify where the expected model name is read from (recorded from pre-stop config/log rather than hardcoded); track log progress by pre-start `(inode, byte_offset)` with truncation/inode-change reset instead of timestamps; re-verify both tray and Whisper PIDs are still alive *after* the final log line; and add tests for missing mic line, post-Ready crash, and log truncation/rotation.

5. **HIGH — Restore drops tray desktop/audio session environment capture and `.desktop` `Exec=` parsing, and leaves logout/unattended failure notification weak.** Relying only on `systemd --user`'s 4 checked variables omits `PULSE_SERVER`, `XDG_CURRENT_DESKTOP`, `XDG_SESSION_TYPE`, `LANG`, etc., which `~/voice-stop.sh` explicitly saved from `/proc/$tray/environ`, and naive splitting of `.desktop` `Exec=` breaks on quoting/`%` field codes/`Path=`. Change Sections 2 and 4 to capture the allowlisted GUI/audio env vars from `/proc/<tray_pid>/environ` (falling back to `systemd --user` env only if absent) and pass them via `EnvironmentFile=` (mode 0600) or `-E` to `voice-typer-tray-restored.service`, parse `.desktop` `Exec=` per Desktop Entry spec (`shlex.split` + strip `%` field codes + honor `Path=` fallback), note logout-with-lingering in KNOWN LIMITS, and persist a non-tmpfs failure marker/log (e.g. `~/.local/state/evoharness-bench/last-restore-failed.json`) alongside `notify-send` so unattended failures aren't silently lost.

6. **HIGH — Ollama unload is fire-and-forget and will race with Whisper on the 8 GB GPU.** Ollama has no single unload-all endpoint and can still hold VRAM from an in-flight inference just after the runner is killed. Change Section 4 to: query `GET /api/ps`, send `keep_alive: 0` for each loaded model (handling both generate and embed models if applicable), poll `/api/ps` (and optionally free GPU memory) up to a bounded timeout until empty before starting Whisper, and define explicit behavior when Ollama is unreachable (warn and proceed with restore so a dead Ollama never blocks dictation restore). Update T6 and add tests for slow unload and unreachable Ollama.

7. **HIGH — Stale `state.json` across invocations can mask a failed stop or trigger wrong restores.** Because `state.json` uses a fixed path, a Run 2 `_stop` crash/timeout before writing `state.json` causes `ExecStopPost=_restore` to read Run 1's state, and a `_restore` crash/timeout leaves `status: "restoring"` rather than `restore-failed`. Change Sections 2, 4, and 5 so `_restore` checks `state["invocation_id"] == os.environ["INVOCATION_ID"]` (exiting cleanly as "nothing stopped in this invocation" if missing/mismatched rather than acting on Run 1's state), and `supervise.py run` exits 70 for ANY state other than `status == "restored-verified"` matching this invocation's `invocation_id` (including `restoring` or missing after `_stop` ran). Add tests for both cases.

8. **MEDIUM — Systemd-owned dictation units (`voice-typer.service` / `voice-to-text.service`), orphaned Whisper, and wedged-process stop escalation are omitted.** If `voice-typer.service` or `voice-to-text.service` is active, killing its processes directly lets systemd respawn them; if tray is already dead while Whisper is orphaned, `_stop` must still clear Whisper; and if tray hasn't exited before Whisper is signaled (or Whisper ignores SIGTERM), respawn or failed restore occurs. Change Sections 2 and 3 to inspect `/proc/<pid>/cgroup` (plus explicit unit checks for `voice-typer.service` and `voice-to-text.service`) to record and stop/restore systemd owners via `systemctl --user`, wait for tray exit before signaling Whisper, always stop orphaned Whisper even when tray wasn't running, escalate Whisper to SIGKILL after a short SIGTERM grace period, and add tests for each.

9. **MEDIUM — Foreground signal handling ignores process-group SIGINT to `systemd-run --wait` and repeated signals (`UNVERIFIED: could not run`).** Terminal Ctrl-C sends SIGINT to both `supervise.py` and `systemd-run --wait`, causing `systemd-run` to detach before unit registration/teardown; a second signal can interrupt `systemctl --user stop` before restore finishes. Change Sections 1 and 5 to run `systemd-run` in its own session/process group (or launch non-blocking and monitor unit state after registration), make the INT/TERM/HUP handler idempotent (latch signal, ignore repeats while waiting for `systemctl --user stop` to complete through `ExecStopPost=`, then return 130/143/129 or 70 if restore unverified), and strengthen T13 to verify waiting for termination/restore and repeated-signal idempotency.

10. **MEDIUM — Runner gate has gaps in unit-property verification, Colibri state checking, process matching, and `--attended-services-stopped` isolation (`UNVERIFIED: could not run`).** Gate Check 2 doesn't verify `ExecStopPost` is configured or `RuntimeMaxUSec` is finite for `--split test`; Check 4's Colibri check can misread `deactivating`/`activating` if it only checks `systemctl is-active` exit code; process matching isn't specified to avoid matching `run.py`'s argv or `stuck_key_watch.py`; `--split test --attended-services-stopped` isn't explicitly rejected without a supervisor; and `--split dev` admission mechanism recording is omitted. Change Section 6 to specify exact checks (`ActiveState=active`, non-empty `ExecStopPost`, finite `RuntimeMaxUSec` for `--split test`, Colibri `ActiveState` in `{inactive, failed}` with `SubState` dead/failed, `/proc/<pid>/cmdline` exact script basename matching excluding self and `stuck_key_watch.py`, and `--attended-services-stopped` ignored for `--split test`), record admission mechanism for both splits, and add corresponding gate tests.

11. **MEDIUM — Resolve unspecified/drifting edges before coding: `stuck_key_watch.py`, dirty checkout, `--owner-approved-decision`, and daytime mode.** Change the plan to: (a) verify on the rig that `stuck_key_watch.py` does not restart `voice_typer_tray.py` on keypress; (b) cut the dirty-checkout check from `supervise.py` (keep code-cleanliness checks in `benchmarks/run.py`); (c) cut `--owner-approved-decision <sha256>` unless Ryan explicitly wants a CLI speed-bump (and if kept, require hashing the exact bytes loaded by the `dev-decision.json` validator); and (d) record Ryan's decision on single-mode vs `--keep-dictation` (if kept, specify mode in `state.json`, relax Check 4 for dev only, and refuse `--keep-dictation` with `--split test`).

12. **LOW — Keep test fakes out of production `--dry-run`.** Change Section 7 so `--dry-run` validates arguments, inspects live service state read-only, and prints the exact `systemd-run` command and unit properties without importing or running fake process tables/clocks; keep the fake command-runner strictly inside `tests/test_supervise.py`.
