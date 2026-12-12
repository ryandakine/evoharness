UNVERIFIED: could not run

## (a) Contract items missing or done differently

1. **Response-cache hit reporting and replay cache proof (Section 5, Section 8):** `Runner.complete` serves hits from `records-*.jsonl` without incrementing `response_cache_hits` (always `0` on non-crashing runs, including `B5`'s 150 reused `B3` calls). `--phase replay` short-circuits on `outcomes-*.jsonl` and never exercises `run_genome`, `node_cache` reconstruction (`node_cache_hits=0` for `E`), `records`, or `CachedBackend`, and appends replay entries into the live measurement `sessions-*.jsonl` and `node-hits-*.jsonl` files rather than recording them separately. Also, response caches are written as `cache-<hash>-<phase>.jsonl` instead of Section 8's `cache-<hash>.jsonl`.
2. **`dev-decision.json` missing `--phase time` record links (Section 1, Section 7):** `dev-decision.json` links `selection_runs` and `calibration.json`, but omits the file paths for `--phase time`'s evidence logs (`calls`, `records`, `outcomes`, `sessions`, `gpu`, `node-hits`), which are only written into `results.json`.
3. **`A-best` triggered by C3 ineligibility, not only O1's >45/50 rule (O1):** O1 specifies `A-best` only when the top-ranked model exceeds 45/50. `rank_models` sets `a_best = (base != ranking[0])`, which also activates `A-best` when the top-ranked model scores `<= 45/50` but is disqualified under C3. In `--phase time`, `A-best`'s copied rows and summary also retain `arm='A'` instead of `'A-best'`.
4. **Holm-corrected headline verdict omitted from `RESULTS.md` prose (C16):** `comparisons()` computes `supports_improvement` and `interval_level` in `results.json`, but `RESULTS.md` only prints the exploratory label (`no difference shown` / `exploratory difference`) plus raw `Holm p` and `step interval`.
5. **Failure tests do not prove mixed pass/fail continued execution or retry bounds across all error classes (Section 3, C14):** `test_failures_retained_and_disk_resume` injects errors into all 8 tasks via `Recording` (bypassing `APIBackend` retries) and omits arms `A` and `B5`; no test mixes failing and passing tasks in the same arm to verify later questions still score normally after an earlier failure.
6. **WP4 F3 guard covers `numeric_match` only (C1):** `evaluator()` validates `numeric_match` with identity and canary checks, while `votes()` passes `vote_key=numeric_key` without a corresponding check on `numeric_key`.

## (b) Work the contract did not ask for

- `--attended-services-stopped` mandatory CLI flag and `services` attestation dict (the contract requires operator action and telling Ryan, not a CLI flag).
- 4 Hz background GPU polling (`watch()` every `0.25s`) writing `os.fsync`'d lines to `gpu-<ns>-<phase>.jsonl`.
- Duplicating `CachedBackend` storage with `records-<ns>-<phase>.jsonl` for successful calls (persisting terminal errors and E pre-runs is required, but serving all successes out of `records` leaves `CachedBackend` write-only).
- Gitignoring `tasks.jsonl`, `dataset.json`, `LICENSE.gsm8k`, `dev-decision.json`, `results.json`, and `RESULTS.md` in `.gitignore` (Section 8 only specifies gitignoring `cache-<hash>.jsonl`).
- `exploratory_vs_vote` comparisons (every arm vs `B5`/`B3`) in `comparisons()` and `RESULTS.md` (not in the amendment; keep only if required by the unpasted original WP1).

## (c) Bugs

### HIGH

1. **Wrong cache-reuse counts and no-op replay (`Runner.complete`, `Runner.graph_question`, `Runner.votes`, `Runner.mixed`, `main` `--phase replay`)**
   - **Failing situation:** `Runner.complete` returns cached responses from `self.records` without incrementing `self.response_hits`, and raises `EvidenceError` if `CachedBackend.hits` ever increments — so `response_cache_hits` is permanently `0` (even for `B5` reusing 150 `B3` calls). During `--phase replay`, `outcomes` short-circuits every arm before calling `run_genome` or `complete`, so replay reports `0` node-cache hits for `E` and `0` response-cache hits without proving cache reuse.
   - **Tests that pass with bug present:** `test_real_runner_numeric_votes_and_ties`, `test_all_arms_replay_and_sample_isolation`, `test_offline_cli_calibration_selection_timing`.
   - **Fix:** Increment `self.response_hits` on non-error `self.records` hits in `Runner.complete`, and bypass `self.outcomes` lookups when `self.replay_only` is True so replay actually exercises `node_cache` and `records`.

2. **Prompt-fit gate silently passes overflowed rejected calls (`validate_fit`)**
   - **Failing situation:** `validate_fit` only checks `input_tokens + max_tokens + 256 > model.num_ctx` when `rec['reply'] is not None` and returns `True` if `runner.attempts` is empty. In `--phase select`, `--phase time`, and `--phase smoke` (where `validate_fit` is called without `not any(x['errors'])`), a prompt exceeding `num_ctx - max_tokens - 256` that terminates in `ThinkingExhausted`, `EmptyResponse`, `Timeout`, or missing-usage `ValueError` has `reply=None` and passes `validate_fit`.
   - **Tests that pass with bug present:** `test_matching_decision_and_fit_margin`.
   - **Fix:** Return `False` if `not runner.attempts`, and enforce `rec['input_tokens'] + max_tokens + 256 <= model.num_ctx` on every attempt with non-null `input_tokens` (and return `False` if `input_tokens is None` on any accepted reply or non-timeout/non-empty rejection).

3. **Mid-inference GPU offload aborts calibration and base-fit instead of stepping down context or disqualifying candidate (`Runner.complete`, `calibrate`, `main` `--phase select`)**
   - **Failing situation:** On the 8 GB RTX 5060, a model (`qwen3.5-abliterated:9b` at 4096 or a base candidate on C/D) can pass `live_stage`'s empty-prompt load (`prompt: ''`) and only offload to CPU when a real prompt allocates KV cache during `Runner.complete`. The `monitor=True` check then raises `EvidenceError` (`BaseException`), which neither `calibrate`'s `except ValueError:` nor `select`'s `base-fit` `except ValueError:` catches, aborting the run instead of trying `2048` (O3) or setting `eligible[candidate] = False` (C3).
   - **Tests that pass with bug present:** `test_offline_cli_calibration_selection_timing` (`smaller_context`), `test_calibration_gpu_failure_stops_for_replacement_and_log_error_aborts`, `test_calibration_tries_smaller_context_after_gpu_failure`.
   - **Fix:** Subclass `class ResidencyError(EvidenceError): pass`, raise it from monitor residency failures in `Runner.complete`, and catch `(ValueError, ResidencyError)` in `calibrate` and `select`'s `base-fit` loop.

4. **CPU-offloaded responses persisted as valid evidence before monitor check raises (`Runner.complete`)**
   - **Failing situation:** When `self.backend.complete` returns a response while `watch()` or the post-call `check()` detects partial GPU residency, the `else:` block appends a non-pending completed record to `records-*.jsonl` (and `CachedBackend` has already written to `cache-*.jsonl`) before `finally:` raises `EvidenceError`, leaving an invalid CPU-offloaded call on disk that resume/replay accepts as valid.
   - **Tests that pass with bug present:** All tests in `tests/test_benchmark.py`.
   - **Fix:** Stop/join the monitor thread and run the final `check()` (raising `ResidencyError` if `failures`) before persisting the non-pending `record` to `self.record_path` and `self.records`.

### MEDIUM

5. **Output-limit >5% check diluted across arms and polluted by failed calibration probes (`limit_exceeded`, `calibrate`, `main` `--phase time` & `--phase select`)**
   - **Failing situation:** In `--phase time` (and `base-fit`), `limit_exceeded([r])` runs `role_limits(r.attempts)` across all arms pooled together, so if any role prompt text is shared across arms, >5% output-limit finishes in one arm can be diluted below 5% by another. In `calibrate`, `runners.append(r)` keeps failed context probes, leaking their `role_limits` into subsequent `limit_exceeded(runners)` checks and `calibration.json['role_limits']`.
   - **Tests that pass with bug present:** `test_offline_cli_calibration_selection_timing` (`raise_output_limit`, `thinking_limit`).
   - **Fix:** Evaluate `limit_exceeded` per `(arm, role)` using `r.summaries.values()` in `time`/`base-fit`, and only append passing runners to `runners` in `calibrate` (checking `role_limits(r.attempts)` before discarding a failed probe).

6. **Calibration and `base-fit` try `2048` after `4096` already failed prompt fit (`calibrate`, `main` `--phase select`)**
   - **Failing situation:** With `order = [4096, 8192, 2048]`, if `4096` fits on GPU but fails prompt fit and `8192` fails GPU (`gpu_ceiling = 8192`), the loop still runs 200–400 calls at `2048`. At temperature `0.7`, shorter random solver replies can let `2048` falsely pass after `4096` overflowed; in `base-fit`, shrinking `models[3].num_ctx` to `2048` also rewrites `calibration.json` without re-verifying E's judge fit at `2048`.
   - **Tests that pass with bug present:** `test_offline_cli_calibration_selection_timing` (`base_context`, `smaller_context`), `test_calibration_tries_smaller_context_after_gpu_failure`.
   - **Fix:** Track `prompt_floor = 0`, raise it to `max(prompt_floor, context)` on any prompt-fit failure, skip `context <= prompt_floor`, and require full recalibration if `base-fit` would ever reduce a model's `num_ctx`.

7. **`A-best` mislabeled as `'A'` in `--phase time` and unverified by `matching_decision` (`main`, `matching_decision`)**
   - **Failing situation:** When `a_best=True`, `--phase time` copies `best['rows']` and `best['summary']` directly from `select-{best}`, leaving `arm='A'` on all `rows['A-best']` and in `decision['timing']['A-best']['arm']` and `results.json`. `matching_decision(..., complete=True)` only checks `{'A', 'B3', 'B5', 'C', 'D', 'E'} <= d['timing'].keys()`, so a missing `'A-best'` timing silently drops `A-best` from the 12-hour projection.
   - **Tests that pass with bug present:** `test_offline_cli_calibration_selection_timing` (`headroom`), `test_decision_checks_complete_selection_and_evidence`.
   - **Fix:** Copy `rows['A-best']` and `r.summaries['A-best']` with `'arm': 'A-best'` in `--phase time`, and require `'A-best' in d['timing']` in `matching_decision` whenever `d['selection'].get('a_best')` is True.

8. **`--phase replay` pollutes live measurement session and node-hit logs (`Runner.finish`, `Runner.mixed`, `main`)**
   - **Failing situation:** `--phase replay` instantiates `Runner` with `phase='time'` and `phase='select-{candidate}'` in `args.output`, so `finish()` and `mixed()` append replay session summaries (`fresh=False`, near-zero wall time) into `sessions-<ns>-time.jsonl` and `sessions-<ns>-select-*.jsonl` and an empty `hits: []` record into `node-hits-<ns>-time.jsonl`.
   - **Tests that pass with bug present:** `test_offline_cli_calibration_selection_timing`.
   - **Fix:** When `self.replay_only` is True, write replay session/node-hit logs under `self.directory / 'replay'` instead of appending to the measured run's JSONL files.

9. **Single transient agent error misclassified as context-fit failure during calibration and `base-fit` (`calibrate`, `main` `--phase select`)**
   - **Failing situation:** `passed = validate_fit(...) and not any(x['errors'] ...)` treats a single transient `EmptyResponse` or `Timeout` (after retries) in a 200–400 call probe identically to a context overflow, causing `calibrate`/`base-fit` to escalate to `8192` or disqualify a valid base candidate as `'C/D prompt fit or GPU residency'`.
   - **Tests that pass with bug present:** All calibration and CLI tests in `tests/test_benchmark.py`.
   - **Fix:** Raise an operator-actionable error when a probe fails only due to non-`PromptTooLong` transient errors rather than treating it as a context-size failure.

### LOW

10. **Mismatched `RESULTS.md` tables when `B5` is requested without `B3` (`Runner.execute`, `report`)**
    - **Failing situation:** `--arms A,B5` still populates `self.summaries['B3']` inside `votes()`, so `RESULTS.md` omits `B3` from the accuracy table (`rows.items()`) but includes `B3` in the error and `role_limits` tables (`summaries.items()`).
    - **Tests that pass with bug present:** `test_holm_and_report_comparators`.
    - **Fix:** Iterate `rows.keys()` (not `summaries.items()`) when rendering all per-arm tables in `report()`.

11. **Unescaped role text in `RESULTS.md` `role_limits` table (`report`)**
    - **Failing situation:** Any role string containing `\n` or `|` breaks the Markdown table in `RESULTS.md`.
    - **Tests that pass with bug present:** `test_holm_and_report_comparators`.
    - **Fix:** Collapse whitespace and escape `|` in `role` before formatting the Markdown row.

12. **Arbitrary `models_used` order for arm `E` (`Runner.finish`)**
    - **Failing situation:** `sorted(ids)` sorts by SHA-256 hex `call_id`, so `models_used` for `E` is printed in hash order rather than roster/node order.
    - **Tests that pass with bug present:** `test_all_arms_replay_and_sample_isolation`.
    - **Fix:** Sort `ids` by `self.records[i]['node']` when building `models_used`.

13. **`--phase smoke` overwrites `--phase time` report files (`main`)**
    - **Failing situation:** Running `--phase smoke` writes `RESULTS.md` and `results.json` directly into `args.output`, clobbering any prior `--phase time` outputs.
    - **Tests that pass with bug present:** `test_offline_cli_calibration_selection_timing`.
    - **Fix:** Write `smoke` reports to `args.output / 'smoke'`.

14. **`B5` provisional 10-question ETA includes all 50 `B3` questions (`Runner.start`, `Runner.save`)**
    - **Failing situation:** `start('B5')` sets `progress['B5'][0]` before `B3` starts, so after 50 `B3` + 10 `B5` questions the printed remaining ETA divides `B3 + 10 B5` elapsed time by `10`.
    - **Tests that pass with bug present:** All tests in `tests/test_benchmark.py`.
    - **Fix:** Reset `self.progress['B5'][0] = self.clock()` at the start of the `B5` loop while keeping `start[0]` unchanged for wall timing.

15. **No settle wait on `unload()` and excessive 4 Hz `fsync` + 120s timeout in GPU monitor (`unload`, `Runner.complete`)**
    - **Failing situation:** Checking `/api/ps` immediately after `keep_alive: 0` can fail if Ollama releases VRAM slightly asynchronously; `watch()` issues ~4 HTTP polls and `os.fsync()` calls per second (~28k over 2h) using `ollama()`'s 120s timeout, which can stall `thread.join()`.
    - **Tests that pass with bug present:** `test_gpu_only_intended_model_and_stage_unload`.
    - **Fix:** Poll `/api/ps` briefly (up to a few seconds) in `unload()`, use a short timeout (e.g. `5s`) and `1–2s` interval in `watch()`, and skip `os.fsync()` on routine poll readings.

16. **Unwrapped `httpx` timeout classes classified as `'Other'` instead of `'Timeout'` (`error_type`)**
    - **Failing situation:** If `httpx.ReadTimeout`/`ConnectTimeout` (not a `TimeoutError` subclass) escapes LiteLLM unwrapped, `error_type` returns `'Other'` instead of `'Timeout'`.
    - **Tests that pass with bug present:** `test_failures_retained_and_disk_resume`.
    - **Fix:** Match `'timeout' in name.lower()` in `error_type`.

COMMIT AFTER FIXES
