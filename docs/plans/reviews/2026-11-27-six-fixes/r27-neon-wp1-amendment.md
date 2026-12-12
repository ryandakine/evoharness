UNVERIFIED: could not run

## 1. Drift (vs Ryan's words, WP1, and Taskmaster 22)

### Drops and rewordings
- **Ryan's 2026-12-10 wrapper split (reworded/expanded):** Ryan approved running "picking the base model, timing **one** whole arm" without the wrapper. Section 7 and Order of Work step 5 expand this to complete 50-question dev runs for **all five arms** (A, B3/B5, C, D, E — ~900 extra attended calls with voice typing off).
- **Ryan's 2026-12-10 headroom rule (reworded):** Ryan's Option A says "the base drops to the next model down." Section 1 reinterprets this as roster-order tie-breaking (putting `llama3.2:latest` first and `qwen3:8b` last) and iterative fallback down the ranking.
- **Ryan's standing task-19 rule (reworded into permanent WP1 change):** Ryan's rule is conditional ("until Taskmaster task 19 is done"). Section 2 permanently removes WP1's `--budget-usd > 0` escape hatch for priced models and alters WP1's test ("a priced model without `--budget-usd` is refused").
- **WP1 `--parallel` CLI flag (narrowed):** Section 2 locks measured runs to `--parallel 1` without saying whether `--parallel > 1` is rejected or retained for mock/future use.
- **Task 22 precondition 1 ("Name the base model and the mixed arm four (non-thinking, digests, chosen on the 50 dev questions)") (deferred):** Amendment names the four model tags (`think: false`) but defers digests and the chosen base model to runtime `dev-decision.json`.
- **Task 22 precondition 2 ("pick `num_ctx` and `max_tokens`...") (partially deferred):** Picks `max_tokens=512`, defers final `num_ctx` per model to dev calibration.
- **Task 22 precondition 8 ("cache name includes `num_ctx` and the task 20 commit") (reworded):** Replaces "task 20 commit" with "the full harness commit actually executing the benchmark" (plus clean repo requirement), which causes any doc/test/runner edit between dev and test to invalidate caches and `dev-decision.json`.

### Additions (`needed` vs `scope creep`)
- **Running all five arms on 50 dev questions before test:** `scope creep` (contradicts Ryan's "timing one whole arm").
- **Pre-selection synthetic stress-prompt matrix across all 4 candidate bases × C/D/E roles:** `scope creep` (only E's judge and the actual chosen base's C/D prompts need fitting).
- **`--wrapper-active` flag and wrapper-marker protocol in `benchmarks/run.py`:** `scope creep` (couples task 11 to unbuilt task 23).
- **Repo-wide clean HEAD commit in outer cache hash:** `scope creep` (over-broad invalidation; should track harness code version, not repo HEAD).
- **Separate readable manifest file beside cache:** `scope creep` (duplicates metadata already in `dev-decision.json` and `results.json`).
- **`APIBackend` attempt observer + benchmark-local JSONL call log:** `needed` (required by preconditions 4 and 5; `Response` and `CachedBackend` drop finish reasons, retries, timing, and rejected attempts).
- **Persisted terminal question outcomes for resume:** `needed` (required by precondition 3 because `CachedBackend` does not cache errors).
- **B3/B5 two-phase execution and unique call-ID deduplication:** `needed` (required by precondition 5 to avoid double-counting B3 inside B5).
- **Step 4 stop-for-Ryan if 150-question ETA still exceeds 12 hours:** `needed` (prevents silent over-budget runs).
- **Credential-free process check and local endpoint validation:** `needed` (enforces Ryan's task-19 standing rule).

### What to cut without losing a precondition
- Cut full 50-question dev passes for B3/B5, C, and D before the wrapper; time **E** (worst-case 4-model-swap arm) + reuse A's selection pass, and project B/C/D from measured base-model per-call latency + load time.
- Cut pre-selection synthetic stress tests across all 4 candidates × all roles; check 100% GPU residency for the 4 models at their required contexts and verify prompt fit on real dev questions for E's judge and the selected base's C/D roles.
- Cut the `--wrapper-active` / marker protocol from task 11; let task 23 define its own contract and keep `--split test` gated on `dev-decision.json`.
- Cut the separate cache manifest file (keep one record in `dev-decision.json` / `results.json`).
- Cut the repetitive "Changes to WP1", "What it could break", "KNOWN LIMITS", "Not in this amendment", "Estimated changed lines", and "Review trail" sections (~40% of the doc, zero preconditions added).

---

## 2. Ranked Findings

### HIGH
1. **[Scope / Ryan's decision] Dev timing runs all 5 arms without the wrapper instead of Ryan's approved "one whole arm."**
   Change Section 7 and Order of Work step 5 to time only arm E on the 50 dev questions (plus A reused from selection) before the wrapper, and derive the 12-hour projection from E's measured wall time plus A's per-call rate scaled to B5/C/D.
2. **[Fairness] Headroom fallback breaks the comparison against E.** If the best model scores >45/50, A–D drop to a weaker model while E keeps the >90% model(s), so E beating A–D cannot answer whether a swarm beats a single model.
   Change Section 1 to require running the top-ranked single model solo on the test split as an extra reference line (`A_best`) whenever headroom downgrades A, and compare E against both A and `A_best`.
3. **[8 GB VRAM] `qwen3.5-abliterated:9b` (6.6 GB on disk) + ~0.9 GB desktop leaves ~0.5 GB for CUDA runtime, compute buffers, and KV cache — `num_ctx=4096` (and certainly `8192`) will almost certainly spill to CPU, and requiring `9b` to pass C's judge prompt fit deadlocks the run even if `9b` is only E's solver.**
   Change Section 2 to allow per-role `num_ctx` (e.g., `2048` for `9b` as E's solver, disqualifying it as base if it cannot fit C/D at 100% GPU), explicitly specify Ollama memory settings (`OLLAMA_KV_CACHE_TYPE`, `OLLAMA_FLASH_ATTENTION`, or headless check), and state the fallback if `9b` cannot achieve 100% GPU at any valid context.
4. **[8 GB VRAM] No mechanism to unload models between stages.** Ollama defaults to `keep_alive=5m` and `OLLAMA_MAX_LOADED_MODELS=3`, so smaller models (`llama3.2` + `4B` = 5.3 GB) stay resident together and cause VRAM fragmentation/CPU offload on the next load.
   Change Section 2 to require explicit unload (`keep_alive: 0` or `OLLAMA_MAX_LOADED_MODELS=1`) and an empty/single-model `ollama ps` check before each model stage.
5. **[Code / Resume bug] `node_cache` in `executor.py` is an in-memory `dict`, not persisted, so process-restart resume or disk replay misses `node_cache` and fails Section 6's solver hit gate.** When `node_cache` misses and `CachedBackend` hits, `executor.py:365` still increments `RunResult.calls`.
   Change Section 6 to require repopulating `node_cache` from completed pre-run records (or counting disk `CachedBackend` hits on pre-run keys) across restarts, and align the test with a fresh-process replay.
6. **[Cache invalidation] Including full repo HEAD in the outer cache hash invalidates `dev-decision.json` and all caches on any commit to docs, tests, or `benchmarks/run.py` between dev and test.**
   Change Section 8 to hash only `src/evoharness/` (or pin the harness code commit/tree hash, matching task 22's task-20 intent) instead of repo-wide HEAD.
7. **[Broken test — Section 2] Local-only tests can pass while ambient env vars still leak credentials through LiteLLM (task 19 risk).** `APIBackend._credentials` does not clear `OPENAI_API_KEY`, `OLLAMA_API_KEY`, `litellm.api_key`, or `OLLAMA_API_BASE`.
   Change Section 2's test spec to inject ambient provider key env vars, a `.env` file in cwd, and a remote `litellm.api_base`/`OLLAMA_API_BASE`, and assert the runner refuses to start.
8. **[Broken test — Section 6] Solver pre-run cache test can pass with a `MockBackend` lacking `.fingerprint()` and shared in-memory `node_cache` while failing on real `APIBackend` or cross-process replay.**
   Change Section 6's test spec to include a backend implementing `fingerprint(model)` with `ollama_chat/` `ModelSpec`s and assert zero provider calls on a brand-new `CachedBackend` loaded from disk with an empty `node_cache`.

### MEDIUM
9. **[Fairness] B3/B5 majority-vote tie-breaking (e.g., 1-1-1 in B3 or 2-2-1 in B5) is unspecified.** `numeric_key` groups answers but does not pick a winner on ties.
   Change Section 1/3 to specify a deterministic tie-break rule for B3 and B5 (e.g., lowest sample index wins ties so B3 degrades cleanly toward A, or tie = wrong) and test it.
10. **[Fairness / Cost] Arm E runs later solver batches on questions where an earlier solver already failed, unlike C/D.** `run_genome` with `--parallel 1` aborts layer 1 on the first solver error, whereas Section 3 only tells E to skip the judge, inflating E's calls and time on failed questions.
    Change Section 3 to skip already-failed questions in subsequent E solver pre-run batches as well as the judge batch.
11. **[Fairness] Roster-order tie-breaking in Section 1 biases 50-question ties toward `llama3.2:latest` (entry 1, smallest model) over `qwen3:8b` (entry 4).**
    Change Section 1 to break ties by deterministic tie-breaker run (e.g., extra sample on dev) or reverse-size/explicit priority rather than accidental `models.mixed.json` order.
12. **[Fairness] No truncation-rate gate on `max_tokens=512` for judges/reviewers.** Judges/reviewers must synthesize 2–3 full solutions inside the same 512-token cap as a solo solver, and truncated outputs are silently scored wrong via `extract_answer`'s last-line fallback.
    Change Section 2 to measure `finish_reason == "length"` rate on dev judges/reviewers and define a threshold that triggers raising `max_tokens` before freezing settings.
13. **[Code contradiction — `llm.py:251`] Section 3 claims `timeout=120s` "match[es] the current CLI defaults," whereas `APIBackend.__init__` defaults to `timeout=60.0`.**
    Change Section 3 to state explicitly that `benchmarks/run.py` passes `timeout=120.0`, `retries=2`, `retry_backoff=1.0` to `APIBackend` rather than relying on backend defaults.
14. **[Code contradiction — `llm.py:373-422`] Section 4's observer/test spec treats "missing usage" ambiguously alongside success and expects finish_reason/usage on all rejected attempts, whereas `APIBackend._once` raises non-transient `ValueError` on missing usage and raises `EmptyResponse` on malformed `<think>` reasoning BEFORE reading `usage`/`finish_reason`.**
    Change Section 4 to classify missing usage as a terminal non-retryable `ValueError` ("Other agent errors") and specify moving usage/finish_reason extraction before early rejections in `_once`.
15. **[Code constraint — `cli.py:153-157`] Disconnected prefix graphs for E's solver pre-runs cannot go through `load_spec(PRESETS["mixed"])` because `needs_models: 4` checks `len(identities)` on `active_nodes()`.**
    Change Section 6 to specify constructing the prefix `Genome` directly (not via `load_spec` with `needs_models: 4`) while copying `roles`, `models`, and node indices from the loaded `mixed` spec.
16. **[Broken test — Section 4] Mocking above `litellm.completion` misses `_once` branch ordering and fails to guard silent log-write failures (cf. `executor._log_audit`, which swallows exceptions).**
    Change Section 4's test spec to mock `litellm.completion` directly across all `_once` error paths and add an unwritable-log-path test asserting the run aborts.
17. **[Broken test — Section 3] Resume and B3/B5 sample-failure tests pass with in-memory state or uniform sample-0 injection while broken on disk reload or sample-3/4 failures.**
    Change Section 3's test spec to reload from disk with fresh memory on resume and inject failures specifically at sample index 2 (fails B3 and B5) and index 3 (B3 unaffected, B5 fails).
18. **[Broken test — Section 8] Testing `num_ctx`/`think` cache invalidation with non-`ollama_chat/` model names passes or misbehaves because `APIBackend._settings` (`llm.py:318`) only attaches them for `ollama_chat/`.**
    Change Section 8's test spec to assert end-to-end cache misses and `dev-decision.json` rejection using `ollama_chat/` `ModelSpec`s.

### LOW
19. **[Timing] Linear projection (`test_count / 50 * dev_wall_time`) scales one-time model load/unload overhead by 4×.**
    Change Section 7 to separate one-time model load time from per-question inference time in the ETA formula (or explicitly note it as an upper-bound approximation).
20. **[Code detail — `executor.py:48-52`] `AgentError` stores the underlying exception in `__cause__` (`raise ... from exc`), not an attribute `self.cause`.**
    Change Section 3 to state that error classification inspects `exc.__cause__` on `AgentError` (avoiding fragile string parsing of the formatted message).
21. **[Operations] Endpoint / `ollama ps` locality is ambiguous between laptop (`omarchy`) and rig (`rog`).**
    Change Section 2 to state that the runner executes directly on `rog` against `http://localhost:11434` (so `ollama ps` and endpoint checks target the same host) or specify the exact SSH-tunnel + remote `ollama ps` check.
22. **[Broken test — Section 7] Fake-clock test verifies math only, not timer placement around model load/save.**
    Change Section 7's test spec to assert event ordering (`timer_start` before first load/call, `timer_stop` after last outcome persist).

GO WITH CHANGES

