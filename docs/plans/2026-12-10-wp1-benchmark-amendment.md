# PLAN AMENDMENT — WP1 Benchmark

Date: 2026-12-10  
Repository: `/home/osi/evoharness`  
Branch: `plan/benchmark-mixed-committee`  
Inspected HEAD: `903528a`  
Status: reviewed twice (r27, r28); the Amendments section near the end wins  
Destination: `docs/plans/2026-12-10-wp1-benchmark-amendment.md`  
Taskmaster: 22; implementation in task 11; unattended-run wrapper in task 23

This document amends **“WP1. Benchmark”** in `docs/plans/2026-11-27-six-fixes.md`. Where they differ, this amendment wins. Everything it does not mention stays as WP1 says.

The question remains Ryan’s:

> does any swarm beat a single model, and at what cost?

Ryan’s decisions govern this amendment:

- On 2026-11-29: the mixed preset stays three solvers plus a judge; the benchmark runs free on the rig with the Colibri server stopped.
- On 2026-12-10: compare against the best of the four individual models, selected on the 50 development questions, with the 90% headroom rule moving down that ranking.
- On 2026-12-10: development runs may proceed without task 23’s wrapper. Voice typing is stopped manually while Ryan is not dictating, restored afterward, and Ryan is told. The long test run waits for the wrapper.

## 1. Models and selection of the base model

**Decision**

Use the four entries in `docs/benchmark/models.mixed.json`, in their existing order:

| Entry | Model | Role in E | Thinking |
|---|---|---|---|
| 1 | `ollama_chat/llama3.2:latest` | Solver 1 | Off |
| 2 | `ollama_chat/huihui_ai/qwen3.5-abliterated:4B` | Solver 2 | Off |
| 3 | `ollama_chat/huihui_ai/qwen3.5-abliterated:9b` | Solver 3 | Off |
| 4 | `ollama_chat/qwen3:8b` | Judge | Off |

There is no DeepSeek model in E. All arms use the `ollama_chat/` route so the configured thinking and context settings apply.

After context calibration, run each model alone on exactly the same 50 development questions: the existing 30 search plus 20 select questions. Use the `solo` preset’s instruction, numeric scoring, temperature 0.7, the common output limit from item 2, and one sample per question. Errors count as wrong.

Rank the four models by number correct, descending. Break a tie by the models-file order shown above. Speed and model size do not break ties.

The first-ranked model is the provisional base. If it scores **more than 45/50**, move to the next entry in that ranking. Continue until a model scores at most 45/50. Exactly 90% passes. “Next model down” means the next ranked entry, including tied entries; it does not mean the next smaller model. If all four exceed 90%, stop for Ryan before any test run.

Record both the highest scorer and the selected base. If the headroom rule moves the base down, the report must say so; it must not describe the resulting A as the best individual member.

Use the selected model’s full `ModelSpec`, including `think` and `num_ctx`:

| Arm | Model assignment |
|---|---|
| A | Selected base, one solo agent |
| B3, B5 | Selected base for every vote |
| C | Selected base for all three committee solvers and its judge |
| D | Selected base for both debate solvers, reviewer, and finalizer |
| E | Fixed four-model assignment above |

Keep C, D, and E’s existing preset roles and edges.

Write the decision to `benchmarks/gsm8k/dev-decision.json`. It records all four full model digests, their scores and errors, ranking, tie-break, headroom steps, chosen base, dataset identity, development question IDs, effective settings, harness commit, and links to the supporting run records. Later add the timing decision from item 7. A changed digest or setting invalidates the decision.

**Changes to WP1**

Replaces the fixed `ollama/qwen3:8b` base, the automatic fallback to llama3.2, and E’s outdated roster. The selected model’s solo development pass supplies A’s development result; the other three passes are reported separately as selection work.

**What it could break**

The chosen base may be slower or require more memory than the old fixed base. Fifty questions can produce ties or an unstable ranking. The headroom rule can deliberately select a weaker comparator.

**Test or check**

Offline fixtures prove ranking, roster-order ties, 45/50 staying eligible, 46/50 moving down, repeated downward steps, and all-four-above-90% blocking test execution. Check every node’s actual model assignment. Refuse a test run with a missing, incomplete, or mismatched decision file.

## 2. Context, output limit, GPU fit, and local-only execution

**Decision**

Start with `num_ctx=4096` for each model, as the models file currently specifies. Set **`max_tokens=512` for every agent in every arm**, including judges and finalizers. Keep **temperature 0.7**: `APIBackend` accepts it, and vote samples need variation.

Context belongs in the per-model entries of the models file. There is no `--num-ctx` CLI flag at the inspected HEAD. The runner must carry those entries into A–D as well as E.

Calibrate using development questions only:

- Measure the complete prompts actually sent, including role text, task, input labels, and upstream replies. Use reported prompt tokens from the receiving model; do not use a character-count estimate or add token counts from different tokenizers.
- Exercise E’s judge and the committee, reviewer, and finalizer roles that a candidate base may need. Include stress prompts assembled from the longest development tasks and long solver replies, including replies reaching the output cap.
- Require measured prompt tokens plus the full 512-token output allowance plus a 256-token margin to fit the chosen context.
- Start at 4096. If the prompt does not fit, try 8192. If GPU residency fails, try a smaller context from the allowed sizes **2048, 4096, 8192**, accepting it only if the same prompt-fit check passes. Select one passing value per model and use it consistently across arms.
- If no allowed context satisfies both conditions, stop. Do not silently shorten solver replies, change the model roster, lower temperature, or accept CPU offload.
- Freeze settings before the four-model ranking. If later development evidence requires a setting change, invalidate the decision and repeat selection and affected measurements under the new configuration.

The supplied rig facts are sizing inputs, not proof of fit:

| Resource | Supplied size |
|---|---:|
| RTX 5060 | 8 GB |
| Desktop use | About 0.9 GB |
| Voice typing while running | About 2.1 GB |
| llama3.2 on disk | 2.0 GB |
| Qwen 3.5 4B on disk | 3.3 GB |
| Qwen 3.5 9B on disk | 6.6 GB |
| qwen3:8b on disk | 5.2 GB |

Disk size excludes runtime allocations. Keep only the intended model loaded during each model stage, and use `--parallel 1` for the measured benchmark.

Check `ollama ps`, or the API equivalent, while each model is loaded and processing the calibrated workload. Record its actual context and **100% GPU** residency. Repeat the check at model transitions and during measured runs. An absent or ambiguous reading fails the check. Any CPU offload stops the run and marks its measurements invalid for the intended GPU comparison.

Colibri is stopped for every live benchmark run. For development without the wrapper, tell Ryan before stopping voice typing, establish that he is not dictating, stop it manually, and verify restoration afterward, including after an error. These are attended development sessions only.

No run may use real API keys while task 19 remains open. The runner must not load `.env`; it must use a credential-free process and validate the effective endpoint as the intended local Ollama service or its local tunnel. Reject credential-bearing configurations, other providers, and priced models. A positive `--budget-usd` does not override this restriction. Unpriced local calls use no budget object.

**Changes to WP1**

Sets the previously unspecified output limit, replaces old GPU-availability assumptions, and requires measured residency. Narrows WP1’s priced-model escape hatch to local, credential-free execution.

**What it could break**

A 512-token limit may cut off useful solutions. A larger context may force CPU offload, especially for the 9B model. Stopping voice typing interrupts dictation; without task 23, restoration is manual.

**Test or check**

Offline tests verify effective request settings, local-only rejection, and refusal on missing or partial GPU residency. Live development checks must show both prompt fit and 100% GPU at the final settings. Recheck the existing context-refusal behavior through the installed Ollama/LiteLLM stack. Record output-limit finishes separately from context errors.

## 3. Failures remain in the score

**Decision**

A terminal agent error makes that question wrong for that arm. Keep every scheduled question in the denominator.

Report separate per-arm columns for:

- `PromptTooLong`
- `ThinkingExhausted`
- `EmptyResponse` after retries
- Timeout after retries
- Other agent errors

Also report total questions with an agent error. Per-type columns count affected questions; the attempt records retain every individual failure.

Use two retries for transient errors: at most three attempts. Set a 120-second timeout per attempt and a 1-second exponential backoff, matching the current CLI defaults. Freeze these settings with the decision.

Preserve the backend’s existing distinction: `PromptTooLong` and `ThinkingExhausted` are not retried; transient empty responses and timeouts are. A retry that succeeds is not a terminal question error, but its earlier failures remain recorded and charged.

For B3 or B5, any terminal failure among that arm’s required samples makes its question wrong. Do not reduce the voting denominator. A failure in sample four or five affects B5, not B3.

For E, a terminal solver pre-run failure makes the question wrong and skips its judge. Do not retry it again during committee assembly. Persist terminal question outcomes so resume cannot turn a failed scored attempt into an unreported new sample.

A nonempty reply stopped at the output limit is scored normally and flagged; it is not automatically an agent error.

**Changes to WP1**

Adds an explicit failure policy to scoring, voting, pre-runs, and resume. A failed question is never removed from a paired comparison.

**What it could break**

Failure-heavy arms may score much lower than reports that silently omit errors or vote among surviving responses. Resuming requires recorded terminal outcomes in addition to the response cache.

**Test or check**

Inject each error type into eight fake tasks. Verify unchanged row counts, zero scores, correct error columns, continued execution of later questions, and bounded retries. Test B3/B5’s different sample membership and E’s skipped judge. A resumed run must preserve terminal failures without new calls.

## 4. Save enough detail to diagnose each call

**Decision**

Add an optional attempt observer inside `APIBackend`, at the provider-attempt and response-validation boundary. Recording only outside `CachedBackend` or `run_genome` cannot expose internal retries.

Save a benchmark-local JSONL call log with:

- Run, phase, split, question, arm, node, model, and sample identifiers.
- Model digest, request fingerprint, and prompt identity.
- The reply text exactly as the harness returns it, before answer extraction.
- Reported input and output token counts.
- Provider finish reason.
- Monotonic elapsed seconds for each attempt.
- Attempt number, final attempt count, retry delays, and logical-call elapsed time.
- Error class and safe diagnostic text, including errors followed by successful retries.

For rejected attempts, retain available token counts and finish reason, but do not recover or save rejected raw content. If the harness returns no reply, record that explicitly. If usage or finish reason is unavailable, record `null` and why; do not invent zero usage.

At the inspected HEAD, `Response` contains stripped text and token counts, but does not preserve finish reason, timing, or attempt count. `CachedBackend` persistence also lacks those fields. The observer and benchmark log are required build work.

**Stated limit:** the harness strips inline thinking and discards separate reasoning content. It does not retain raw provider text. This amendment saves the harness-visible reply, not raw output or hidden thinking.

**Changes to WP1**

Adds persistent call diagnostics alongside `results.json` and `RESULTS.md`. Cached responses alone are insufficient evidence for cost or failure diagnosis.

**What it could break**

Instrumentation could miss early validation failures or accidentally change retry behavior. Logs may be larger than the response cache. A failed log write must stop a measured run rather than silently lose evidence.

**Test or check**

Use mocked provider responses to verify success, missing usage, malformed replies, terminal failures, and retry-then-success. Assert exact preservation of harness-visible whitespace, absence of stripped thinking, available metadata on rejected attempts, and unchanged response/error behavior with observation enabled.

## 5. Count real attempts and measure real time

**Decision**

Make the attempt log the source for actual provider calls and known token usage.

Report separately:

- Logical agent calls requested by an arm.
- Actual provider attempts, including unsuccessful attempts and retries.
- Node-cache and response-cache hits.
- Known input/output token totals and attempts with unavailable usage.
- Sum of measured provider-attempt seconds.
- Retry waiting time.
- Whole-arm elapsed wall time.

Do not infer attempts from the nominal calls-per-question table. `RunResult.calls` counts executor backend calls, not all provider attempts. Its token totals can include nominal tokens from node-cache hits. `CachedBackend.misses` is not an attempt counter.

Measure official development costs from fresh execution caches. Use a separate replay check to prove cache reuse. A replay has zero new provider attempts and a measured replay duration; it does not establish fresh inference cost.

Charge E for its solver pre-runs and judge calls exactly once. Link subsequent solver cache hits to their originating calls.

For B3/B5, run the first three samples for all 50 questions as one measured phase, then the additional two samples as another. B3 uses the first phase; B5 uses both. Their overlapping calls retain the same identities. Do not count that overlap twice in the overall experiment total.

A resumed run may aggregate recorded attempts across sessions. Its wall time must identify pauses and sessions; it cannot replace the continuous development timing used for feasibility.

**Changes to WP1**

Makes WP1’s cost columns measured quantities rather than nominal cache-derived totals. Keeps B3 as the first three samples of B5 without claiming its cached replay was a fresh run.

**What it could break**

Actual attempt counts can exceed the nominal arm sizes. Failed requests may prevent an exact total token count. Call-seconds and whole-arm wall time differ because of loading, waiting, and runner overhead.

**Test or check**

A retry-then-success fixture must produce two provider attempts and one logical call. A terminal three-attempt timeout must retain all three durations. Cache replay must add no provider attempts. E and B3/B5 accounting must reconcile by unique call IDs without duplication.

## 6. Prove the model-by-model solver pre-run

**Decision**

Keep E’s three solver batches followed by its judge batch.

The executor’s node-cache key includes the original node number, `ModelSpec`, sample ID, and exact prompt. A freshly numbered one-node graph does not preserve solver 1 or solver 2’s committee identity.

Use a graph with **one active solver while preserving its original node index**. For solver index 0, 1, or 2, make that index the output of a disconnected graph prefix; earlier nodes are inactive. Keep the original role index, model entry, task, and E sample ID. The current executor runs only ancestors of the output, so this needs no executor cache-key redesign.

Retain those node-cache entries until the full committee pass. For a successful question, its three solver lookups must hit and only its judge may make a new provider request. Scope the node cache to this fixed configuration and E’s execution.

Keep sample bases A=0, B=100, C=200, D=300, E=400. B uses samples 100–104; B3 uses 100–102. E’s pre-runs and assembly intentionally share sample 400. Different arms otherwise do not share samples. A’s selected solo development pass comes from the four-model selection runs, which also use sample 0.

**Changes to WP1**

Replaces the ambiguous “one-node graph” instruction with a construction that preserves the executor’s key. Four model stages are the intended schedule; the runner measures actual loading rather than promising exactly four swaps.

**What it could break**

Renumbering, altered role text, a different sample ID, or a changed `ModelSpec` causes misses and extra inference. A failed pre-run must not be retried through a cache miss.

**Test or check**

With eight fake tasks and a recording backend, assert:

- Solver pre-runs make 24 logical calls.
- Committee assembly finds 24 solver node-cache hits.
- Assembly makes exactly eight new judge calls.
- Answers and judge prompts match a direct, uncached committee execution.
- A second complete replay makes zero provider calls.
- Deliberately changing an identity component causes the expected miss.

On development, log hits by original solver node. With no failures, require 150 solver hits and zero solver provider calls during assembly. With failures, require three hits for every question admitted to judging. Any unexpected solver call fails the cache check.

## 7. Whole-arm feasibility, wrapper gate, and owner stop

**Decision**

Before any test-split run, measure complete development passes for A, B3/B5, C, D, and E under the frozen configuration.

For each arm, start its wall timer before its first model load and stop after its last question outcome is saved. Include loading and unloading, solver pre-runs, judge execution, retries, backoff, scoring, and required logging. Exclude manual service shutdown/restoration, but record those separately. Do not insert unrelated calibration or selection work inside an arm timer.

Measure B3 as its first phase and B5 continuously across both vote phases. Measure E from before its first solver batch through its last judge result. Report each arm’s total and total divided by 50. Label that average as batched wall seconds per question, not interactive latency.

The first-ten-question ETA remains provisional. The gate uses all 50 development questions.

For the planned A–E experiment, project:

**Test ETA = test question count ÷ 50 × the sum of measured A, B5, C, D, and E wall times.**

B3’s shared prefix is already included in B5. If B5 is removed, substitute B3’s measured time.

Apply WP1’s 12-hour rule in order:

1. Project the 200-question run.
2. If over 12 hours, remove B5 and retain B3; recompute.
3. If still over 12 hours, use the first 150 questions in the already frozen test order for every retained arm; recompute without inspecting their content or scores.
4. If still over 12 hours, stop for Ryan. Do not reduce the set further or silently drop another arm.

Record every timing, projection, and reduction in `dev-decision.json`. If B5 is removed, the final report omits comparisons against B5 and uses B3, with the change stated.

Only development runs may proceed without task 23. The runner must reject `--split test` unless a wrapper marker is present or an explicit `--wrapper-active` flag is supplied. Both mean that task 23’s completed wrapper is supervising the run; the flag is not permission to omit the wrapper. Record which mechanism admitted execution.

Test execution also requires a matching completed development decision, passed GPU/cache checks, and Ryan’s decision to proceed after reviewing the development evidence. Wrapper presence alone does not authorize it.

**Changes to WP1**

Replaces extrapolation from isolated calls with complete-arm measurements. Makes the 12-hour sequence explicit and adds the wrapper gate. Resolves task 22’s sequencing: its reviewed amendment gates task 11’s build; its measured timing gate is completed using that build before test execution.

**What it could break**

Development questions may underpredict test runtime. Serial execution limits throughput. Model loading is not perfectly proportional to question count. Wrapper availability can delay the test run after development has passed.

**Test or check**

Use a fake clock to prove the timing boundaries, E pre-run inclusion, B3/B5 accounting, and ordered 12-hour reductions. Verify rejection of test execution without a decision, with stale settings, and without a wrapper marker or flag. Conduct a task 23 integration check before the owner-authorized test run.

## 8. Cache identity and invalidation

**Decision**

Keep WP1’s git-ignored `benchmarks/gsm8k/cache-<hash>.jsonl` layout.

Use `APIBackend.fingerprint(model)` for effective request settings. At the inspected HEAD it includes a response-policy version and settings such as endpoint, temperature, output limit, `num_ctx`, thinking, and the context-protection switches.

Do not implement a second request-settings hash. Build the outer benchmark namespace from:

- Each model’s name, full digest, and existing backend fingerprint.
- The full harness commit actually executing the benchmark.
- Dataset and split identity.
- Benchmark sample-policy version.
- Frozen timeout and retry settings, which the existing fingerprint excludes.

The outer hash combines the existing fingerprints with benchmark metadata; it does not duplicate their settings logic. Save a readable manifest beside the cache and reference it from the decision file.

The eventual implementation commit replaces `903528a` in execution records. Require a clean tracked code/configuration state for official measurements so the commit identifies what ran.

A different namespace starts fresh node caches and terminal-outcome records as well as a new response cache. Model tags alone are insufficient identity.

**Changes to WP1**

Extends cache identity to include context, thinking, and the executing harness commit while reusing the fingerprint already implemented in `llm.py`.

**What it could break**

A code or model update intentionally causes cold caches and invalidates development evidence. Old caches cannot supply missing attempt metadata.

**Test or check**

Verify cache namespace changes when a digest, harness commit, temperature, output limit, context, thinking setting, or effective endpoint changes. Equal effective settings must retain equal backend fingerprints. Preserve fingerprint behavior for prices and credentials; never put credential values in manifests. Confirm replay makes zero new provider calls.

## Order of work

1. Obtain the two outside plan reviews and resolve their findings. Task 11 then builds the runner, attempt recording, decision-file handling, and offline checks. Task 23 remains a separate wrapper task.
2. Run the offline suite and required repository checks. These must pass before live development work.
3. Conduct attended development calibration and the five-question smoke check, with Colibri and voice typing stopped as described above. Verify GPU residency, context handling, diagnostics, and cache behavior. Restore services afterward.
4. Run all four solo candidates on the 50 development questions under frozen settings. Write the ranking and base-selection portion of `dev-decision.json`.
5. Complete and time the development arms. Reuse the selected candidate’s measured solo pass for A. Apply the 12-hour rule and finalize the decision file. Any configuration change invalidates the affected evidence and requires remeasurement.
6. Stop for Ryan with the development scores, errors, selection, GPU checks, cache proof, timings, and projected test schedule. Do not start the test split.
7. Only after Ryan chooses to proceed and task 23’s wrapper is ready, run the frozen test experiment and produce WP1’s results and README update.

## KNOWN LIMITS

- This amendment was prepared by read-only inspection. The branch and HEAD were checked. Relevant code in `cli.py`, `llm.py`, `executor.py`, `mixed.py`, `fitness.py`, and `genome.py`, plus relevant test definitions and Taskmaster entries, was inspected. No tests, model calls, GPU probes, or benchmark runs were performed.
- There is no `benchmarks/` directory at the inspected HEAD. The runner and its acceptance checks are proposed work.
- Full GPU residency, suitable context sizes, model digests, base selection, and whole-arm feasibility remain unmeasured.
- Development prompt-fit checks establish an observed bound, not a guarantee for every unseen test prompt. A later context failure is scored wrong; it does not permit tuning on the test split.
- Thinking-off requests do not prove a model never generates reasoning. Only harness-visible text is retained. Raw text and discarded thinking cannot be reconstructed.
- Token usage may be unavailable after transport failures. Report the known total and missing-usage count.
- Sample IDs separate cached draws; `APIBackend` does not use them as provider random seeds. Temperature 0.7 does not guarantee different answers or reproducible fresh runs.
- Model selection on 50 questions is noisy. The headroom fallback may weaken the comparator, and must remain visible in the report.
- GSM8K contamination and WP1’s statistical precision limits remain. A reduction to 150 questions requires reporting intervals for that actual sample size.
- GPU residency checks and wrapper markers provide operational evidence, not absolute guarantees against later service restarts or incorrect operator assertions.
- Task 19 remains open. No real credentials are permitted in these runs.

## Not in this amendment

- Changing the mixed preset’s three-solvers-plus-judge structure.
- Changing preset prompts, adding tools, or shortening solver replies before judging.
- Fixing task 19, numeric-parser defects, or unrelated work packages.
- Implementing task 23’s service-control and recovery mechanism.
- Paid models, remote API comparisons, additional datasets, or additional benchmark arms.
- Moving evolved arm F ahead of publication of A–E.
- Changing WP1’s remaining sampling, scoring, bootstrap, publication, or reporting commitments.
- Writing files, updating Taskmaster or a ledger, sending messages, committing, pushing, deploying, or initiating reviews during preparation of this document. Claude manages those actions.

## Estimated changed lines

Estimate for the new `benchmarks/run.py`: **600–900 added lines**, including argument handling, gates, arm execution, selection, timing, cache coordination, and report assembly.

Allow separately for approximately **60–120 lines** of backend observation support and **250–450 lines** of offline tests. These are planning estimates, not a measured diff. Reuse existing presets, scoring, bootstrap functions, and request fingerprints.

## Amendments after the two plan reviews (2026-12-12) — these win over the text above

Reviews: `reviews/2026-11-27-six-fixes/r27-neon-wp1-amendment.md` (Gemini Neon, GO WITH CHANGES) and `r28-codex-wp1-amendment.md` (Codex, fresh session, GO WITH CHANGES). Grok was to be the second reviewer but its login was rejected; Codex also wrote this amendment, so r28 is less independent than a third lane would have been.

### Owner decisions taken after the reviews (Ryan, 2026-12-12)

- **O1. The 90% rule stays, with a reference row (r27 H2, r28 drift 1).** If the top-ranked model scores above 45/50 and the base moves down, the top-ranked model also runs alone on the test questions as arm **A-best** (sample base 500, one call per question). E is compared against A-best; B3, B5, C and D are compared against A (the base). If the rule does not fire, A is the top-ranked model and there is no A-best row. `RESULTS.md` labels each comparison with its comparator, and never calls A "the best single model" when the rule fired. A-best's time is added to the 12-hour projection.
- **O2. All five arms are timed on the 50 development questions (r27 H1 declined by the owner; r28 drift 2).** Ryan was told "timing one whole arm"; asked again with the real size, he chose all five. Stated workload before calibration, smoke checks and retries: 200 selection calls + 250 vote calls + 200 (C) + 200 (D) + 200 (E) = **1,050 nominal calls**, attended, voice typing off, at a time he picks.
- **O3. The 9b model and the 8 GB card (r27 H3).** Whether `qwen3.5-abliterated:9b` sits fully on the card is measured first, with voice typing stopped. If it does not at 4096, try 2048. If it still does not, it is replaced by a smaller non-thinking model pulled to the rig, and Ryan is told which before it is used; `docs/benchmark/models.mixed.json` and section 1's table change with it. No arm runs with any model partly on the processor.

### Corrections folded in (no owner decision needed)

- **C1. Scoring and voting are numeric everywhere (r28 HIGH 1, r27 M9).** The runner passes `scorer=numeric_match` to every arm and `vote_key=numeric_key` to B3 and B5, with the runner guards WP4's fix plan already requires (`docs/plans/2026-11-27-wp4-fix-plan-v2.md`, F3). A and B use the same solo instruction. A vote tie goes to the tied answer whose first vote has the lowest sample index. Tests go through the real runner with formatted answers (`$18`, `18.0`, `18`), and cover 1-1-1 and 2-2-1 ties.
- **C2. `--split test` and the wrapper (r28 HIGH 2, r27 scope note).** No `--wrapper-active` flag and no marker file. Until Taskmaster 23 exists the runner refuses `--split test` outright. Task 23 defines how a live supervisor identifies itself to the runner and adds that check, with tests for a stale marker and a dead supervisor. The test split also needs a complete, matching `dev-decision.json`.
- **C3. Context per model, and who can be base (r27 H3).** `num_ctx` is chosen per model. A model that cannot hold the committee-judge and debate-finalizer prompts at 100% GPU is not eligible as base but may stay an E solver at the context its solver prompt needs. The synthetic stress-prompt matrix in section 2 is cut: fit is checked on the real development prompts for E's judge and for the selected base's C and D roles, with the 256-token margin. A later overflow on a test question is scored wrong.
- **C4. One model on the card at a time (r27 H4, r28 M "residency").** The runner unloads the previous model before each model stage (`keep_alive: 0` on an unload request) and checks that the server lists only the intended model, fully on the GPU, before and during the stage. Every timed arm, and every candidate's solo pass, starts from the same state: nothing loaded. Its first load is inside its timer.
- **C5. The node cache is in memory only (r27 H5, H8; r28 M "masking").** `run_genome`'s `node_cache` is a dict that does not survive a restart. On resume the runner rebuilds it from the persisted pre-run records before assembling E. The acceptance test for solver reuse asserts node-cache hits directly with the response cache disabled, uses a backend that implements `fingerprint` with `ollama_chat/` model specs, and includes a fresh-process replay with an empty node cache. Codex's probe showed the weaker test passing with sixteen node misses hidden by response-cache hits.
- **C6. Cache identity is the running code, not the repo head (r27 H6).** The namespace uses the git tree hash of `src/evoharness` and the blob hash of `benchmarks/run.py`, and those paths must be clean. Commits to docs, tests or task files do not invalidate caches or the decision file. The code must include the Task 20 fixes (commit 36cf10a or later). The separate manifest file is cut; the same facts are recorded in `dev-decision.json`.
- **C7. Local only, and the tests that prove it (r27 H7, drift 3).** The runner refuses to start when a known provider key variable is set in its environment, when a `.env` file would be loaded, or when the effective endpoint is not loopback. Tests inject each of those and assert the refusal. This restriction is tied to Taskmaster 19: when 19 is done, WP1's original rule (priced models need `--budget-usd`) applies again.
- **C8. E's failures (r27 M10).** A question whose solver failed is skipped in later solver batches as well as in the judge batch, as C and D stop at the first failed agent.
- **C9. Ranking ties (r27 M11).** Ties in the four-model ranking go to the model with fewer agent errors, then to roster order. The decision file records that a tie happened.
- **C10. The 512-token limit is provisional (r27 M12, r28 drift 5).** The development run reports, per role, the share of calls that stopped at the output limit. If any role exceeds 5%, the limit is raised to 1024 once and calibration is redone before settings are frozen.
- **C11. Explicit backend settings (r27 M13).** The runner passes `timeout=120`, `retries=2`, `retry_backoff=1.0` to `APIBackend`; the backend's own default timeout is 60 seconds.
- **C12. What an attempt record holds (r27 M14).** Fields the backend never reached are `null` with the reason. Missing usage is a non-retried `ValueError`, counted under "other agent errors". `_once` is not reordered to extract more.
- **C13. Building E's pre-run graphs (r27 M15).** The single-active-solver graph is built as a `Genome` directly, with roles, models and node indices copied from the loaded mixed spec. It does not go through `load_spec`, whose `needs_models` check would refuse it.
- **C14. Failure tests use both real paths (r28 M, r27 M17, L20).** Voting raises the bare exception; graph execution raises `AgentError` with the cause in `__cause__`. Tests inject failures through both, reload from disk on resume, and fail sample index 2 (B3 and B5 wrong) and index 3 (only B5 wrong).
- **C15. Other test tightening (r27 M16, M18, L22).** Attempt-log tests mock `litellm.completion` across every `_once` error path and include an unwritable log path that must abort the run. Cache-identity tests use `ollama_chat/` specs. The timing test asserts event order: timer start before the first load, stop after the last outcome is saved.
- **C16. The headline claim (r28 M "multiplicity").** The swarm-versus-single comparisons form one family; the headline "a swarm beat a single model" needs an interval that excludes zero after Holm correction across that family. Uncorrected intervals are shown and labelled exploratory.
- **C17. Where it runs (r27 L21).** The runner executes on the rig against `http://localhost:11434`, so the model server and the residency check are the same host.
- **C18. The projection is an upper bound (r27 L19).** Scaling development time by question count also scales one-time loads; the write-up says so.
- **C19. Taskmaster order (r28 drift 4).** Task 11 (build the runner) no longer depends on task 22. Task 22 stays open until the development measurements and `dev-decision.json` are complete, and the test-split run depends on it.

### Declined

- r28 drift 3 (drop the stop for Ryan before the test run): kept. The test run is long, unattended, and stops his voice typing; he sees the development scores, timings and projection first.
- r27 "cut the repeated sections": not done; the text above is left as written and this section wins.

## Roster change after the GPU measurement (2026-12-12)

Measured on the rig with voice typing stopped (desktop alone holds 1.3 GB of the 8 GB card), each model loaded alone: `llama3.2` and `qwen3.5-abliterated:4B` sit fully on the card at 4096; `qwen3:8b` only at 2048 (9% on the processor at 4096); `qwen3.5-abliterated:9b` is about a quarter on the processor at 2048, 4096 and 8192.

Owner decisions (Ryan, 2026-12-12), under O3:
- `qwen3.5-abliterated:9b` is out. `gemma3:4b` (3.9B parameters, 3.3 GB, no thinking mode) is the fourth model; pulled to the rig the same day.
- `qwen3:8b` stays as a solver at `num_ctx` 2048; it cannot be the judge, whose prompt needs more.
- The judge is the highest-ranked model on the 50 development questions among those that hold the judge's prompt fully on the card; the other three are the solvers. Until selection has run, `docs/benchmark/models.mixed.json` lists `gemma3:4b` last (the judge position) as a placeholder; the file is reordered once after selection and the change recorded in `dev-decision.json`. If reordering invalidates the selection evidence, selection is rerun.

Section 1's table is superseded by this roster. Not yet verified: `gemma3:4b` fully on the card (with voice typing running it was 19% on the processor; with it stopped there is room, to be confirmed by calibration).

## Fix note after the first code review (2026-12-12)

Source: Gemini Neon code review of the uncommitted runner, `reviews/2026-11-27-six-fixes/r29-neon-code-wp1-runner.md`, COMMIT AFTER FIXES (4 HIGH, 5 MEDIUM, 7 LOW). Round 1 of 2. Rule for the builder: each item gets a failing test first; an item that cannot be reproduced is dropped and recorded here, not fixed on trust.

**To fix (file `benchmarks/run.py` unless noted; tests in `tests/test_benchmark.py`)**

- **X1 (r29 H1, M8, (a)1). Cache-reuse numbers and the replay proof.** Count a response-cache hit when a saved record is served. `--phase replay` must go through `run_genome`, the node cache and the saved records, not stop at saved outcomes, and must write its own logs under a `replay/` folder, never into the measured run's files. Test: after a timed run, replay reports the expected node-cache hits for E, 150 reused vote calls for B5, zero provider calls, and leaves the measured logs byte-identical.
- **X2 (r29 H2). The prompt-fit gate.** `validate_fit` fails when there are no attempts, and applies `input_tokens + max_tokens + 256 <= num_ctx` to every attempt that reports input tokens, including attempts that ended in an error. Test: an overflowing prompt that ends in `ThinkingExhausted` or `EmptyResponse` fails the gate.
- **X3 (r29 H3). A model that leaves the GPU mid-call.** A residency failure raised during a call is a distinct error that calibration and the base-fit loop catch, so calibration steps to the next context (owner decision O3) and base-fit marks the candidate ineligible (C3). Everywhere else it still stops the run. Test: a fake server that reports partial GPU only after a real prompt.
- **X4 (r29 H4). No evidence from a call that ran partly on the processor.** The residency check finishes before the call's record is saved; a failed check saves nothing as a completed call, in the records file or the response cache. Test: after such a failure, resume and replay find no usable record for that call.
- **X5 (r29 M5). The 5% output-limit check** is evaluated per arm and role, and failed calibration probes do not feed it.
- **X6 (r29 M6). Context order.** Once a context fails prompt fit, no smaller context is tried for that model. If base-fit would lower a model's context, stop and require recalibration.
- **X7 (r29 M7, (a)3). A-best rows carry `arm: "A-best"`,** and a decision that says A-best exists is incomplete without A-best timing. Kept as built: A-best also appears when the top scorer is ineligible as base under C3, so the strongest single model is always in the table.
- **X8 (r29 M9). A transient error is not a fit failure.** A probe that fails only through `EmptyResponse` or timeouts stops with a message for the operator; it does not move to another context or disqualify a candidate.
- **X9 (r29 (a)2, (a)4). Decision file and report.** `dev-decision.json` links the timing run's evidence files. `RESULTS.md` states the Holm-corrected headline in words.
- **X10 (r29 (a)5, (a)6). Tests and guard.** One test mixes failing and passing questions in the same arm, for A and B5 as well, through `APIBackend` retries. The start-up guard also checks `numeric_key`.
- **X11 (r29 (b), L13, L15, L16; small, done in the same pass).** `.gitignore` stops ignoring `tasks.jsonl`, `dataset.json`, `dev-decision.json`, `results.json` and `RESULTS.md` (WP1 stores them in the repo); caches, logs and records stay ignored. Smoke reports go to a `smoke/` folder so they cannot overwrite a timed run's report. The GPU watcher polls about once a second with a 5-second request timeout and no `fsync` per reading, and `unload` waits a few seconds for the server to release the model. An error whose class name contains "timeout" counts as a timeout.

**KNOWN LIMITS (r29 items not fixed)**

- (a)1: response caches are named per phase (`cache-<hash>-<phase>.jsonl`), not one file per hash.
- (b): the `--attended-services-stopped` flag and the records file beside the response cache are kept; every-arm-versus-vote comparisons are kept and labelled exploratory.
- L10: asking for B5 without B3 shows B3 in some tables and not others. L11: role text with `|` or a newline breaks a table row. L12: E's model list prints in hash order. L14: B5's first-ten ETA includes B3's time.

**Review.** Round 2 is verification only: Gemini Neon on the fix diff before the commit.

**Result of round 2 (2026-12-12).** Fixes built by Codex, a failing test first for each; laptop: 422 passed, 3 skipped, ruff clean. Gemini Neon verification, `reviews/2026-11-27-six-fixes/r30-neon-verify-wp1-runner.md`: X1-X4 and X6-X11 fixed, X5 partly; verdict COMMIT AFTER FIXES for two MEDIUM regressions and three LOW. The two-round cap is reached, so these are recorded, not fixed, and the code is committed as reviewed. A third round needs the owner's OK.

**KNOWN LIMITS from round 2 (all in calibration and base-fit, which are attended runs)**

- r30 M1: a failed or timed-out request to the server's loaded-models list during a call is treated as "model left the GPU", so calibration would lower the context or base-fit would disqualify a candidate. Operator check: any context step-down or disqualification must be matched to a GPU reading that actually shows processor use; otherwise rerun the phase.
- r30 M2: for a model calibrated at 2048, base-fit tries 2048, then 8192, and stops without trying 4096. Today this only concerns `qwen3:8b`, which was measured not to fit the card at 4096, so the outcome is the same.
- r30 L3: an overflowing probe that also hits the output limit can push the limit to 1024 (X5 partly fixed). r30 L4: on replay, B5's reuse count includes B3's (400, not 250); measured runs are unaffected.
- r30 L5 (smoke outputs not ignored): fixed, one line in `.gitignore`.

## Third round (owner OK 2026-12-12): what the first live run found

Ryan, 2026-12-12: "Ok for third round." Scope he was given: the model-load fix, the two MEDIUM items left from review r30, and anything else a live run on the rig turns up.

**What happened.** The first real run (`--phase smoke`, rig, voice typing stopped) ended after one question with "GPU residency failed; measured run invalid" while the model was fully on the card.

**Cause, proven by probe on the rig (Ollama 0.32.5, `llama3.2`, loaded-model list polled every 0.1 s during the first call after a load):**

| Model loaded with | First real call sends | Polls that saw an empty list | Reload |
|---|---|---|---|
| `/api/generate`, `num_ctx` only (what `live_stage` does) | `num_ctx` only | 0 | no |
| same | + `num_predict`, `temperature` | 0 | no |
| same | + `think: false` | 0 | no |
| same | + `truncate: false`, `shift: false` | 25 | yes, 2.7 s |
| `/api/chat`, empty messages, `truncate: false`, `shift: false` | everything a real call sends | 0 | no |

Every real call sends `truncate: false` and `shift: false` (the Task 20 fail-loud settings). A model loaded without them is reloaded on the first call, the server lists no loaded model for about 2.7 seconds, and the residency check reads that as a failure. No offline test could show this.

**Diagnostic run (not evidence).** A wrapper outside the repo replaced only the load step with the last row of the table and ran the unchanged runner into a scratch folder on the rig: smoke passed (105 calls, six arms, no errors), calibration passed (settled on 1024 output tokens; contexts 4096 / 4096 / 2048 / 4096; largest judge prompt 2,402 tokens). Selection and timing diagnostics were started the same morning; anything they find is added below before the build.

**To fix (`benchmarks/run.py`; tests in `tests/test_benchmark.py`; a failing test first for each)**

- **Z1. Load a model the way a real call uses it.** `live_stage` loads through `/api/chat` with an empty message list, `keep_alive: -1`, `options.num_ctx`, top-level `truncate: false` and `shift: false`, and top-level `think` when the model spec sets it. The residency check after the load is unchanged. Offline test: the load request's path and body carry those fields. Opt-in live test (skipped unless `EVOHARNESS_OLLAMA` is `http://localhost:11434`, so it runs only on the rig): after `live_stage`, one real call through `APIBackend` with the loaded-model list polled every 0.1 s never sees an empty list.
- **Z2 (r30 M1). Only a real residency reading is a residency failure.** In the per-call watcher, a `ValueError` from `check_residency` becomes `ResidencyError`; any other failure (timeout, connection error) stops the run as an `EvidenceError` for the operator and does not make calibration lower a context or base-fit disqualify a candidate.
- **Z3 (r30 M2). Base-fit tries every allowed context.** When a context fails on GPU residency during base-fit, smaller contexts not yet tried and above the prompt floor are still tried; the candidate is ruled out only when none is left.

**Not in this round:** r30 L3 and L4 stay KNOWN LIMITS.

**Stated limit seen live.** At 1024 output tokens, `qwen3.5-abliterated:4B` in the "different approach" solver role still stopped at the limit on 10-12% of the 50 development questions (it writes long explanations; it is not thinking text). Per C10 the limit is raised once only, so this stays, is recorded as `output_limit_still_high`, and shows in the per-role table of `RESULTS.md`.

**Selection and timing diagnostics (same wrapper, not evidence; rig, 2026-12-12 07:28 to 09:05).** Both phases ended without a fault, so no runner change beyond Z1 to Z3 came out of them. GPU and cache checks passed; 1,050 calls, no agent errors, no retries.

| Run on the 50 development questions | Correct | Whole-arm time |
|---|---|---|
| `llama3.2` alone | 40 | |
| `qwen3.5-abliterated:4B` alone (arm A: the base under the 90% rule) | 43 | 142 s |
| `qwen3:8b` alone (best-model reference row) | 48 | 156 s |
| `gemma3:4B` alone | 47 | |
| B3, vote of three | 47 | 413 s |
| B5, vote of five (time includes the B3 samples) | 47 | 696 s |
| C, committee on the base model | 28 | 1,036 s |
| D, debate on the base model | 43 | 864 s |
| E, mixed committee | 42 | 828 s |

The 90% rule passed over the two models above 45 of 50. Projection for the 200 test questions: 14,888 s (4.1 hours), an upper bound. Judge slot: `qwen3:8b` scored highest but runs at a 2,048-token context and judge prompts measured up to 2,402 tokens in calibration and 2,572 in the timing run, so the judge is the next model, `gemma3:4B`, which is already last in `docs/benchmark/models.mixed.json`.

**Found in the saved answers, outside the runner (owner decision pending; nothing changed).** Three behaviours of `src/evoharness` score right answers as wrong:

1. **The judge names a solver.** The reply ends "Answer: Agent 1", `extract_answer` returns "Agent 1" and the number read is 1. Arm C: 12 of 50, plus 2 where the right number is followed by "(Agent 0 ...)". Arm E: 4 of 50. The judge instruction in the `committee` and `mixed` presets says "decide" without saying that the answer to the task is wanted.
2. **"Answer:" followed by a line break.** With the number on the next line, `extract_answer` returns blank. Arm D: 2 of 50 (5 of 50 in the base-fit probe).
3. **Thousands written with a narrow no-break space** ("14 000", U+202F). `canonical_number` reads only the last group. Arm A on the base model: 1 of 50; arm C: 2; arm D: 1.

These are product changes with their own fix plan, not runner fixes. Official development runs wait for the owner's decision, because fixing any of them changes the scores.

**Owner decision (2026-12-14).** Ryan: "For all the questions, just do your recommendation." The recommendation was to fix all three before the official development runs, and for the judge to reword the instruction only. Plan and results: `2026-12-14-answer-scoring-fix-plan.md`. Two consequences for this benchmark plan:

- The judge role text of C and E changes, where section 1 said to keep C, D and E's preset roles. This decision wins for the judge role; solver, reviewer and finalizer roles and all edges stay as they were.
- The trial numbers in the table above were measured with the old answer reading and the old judge instruction. They are superseded as a guide to what the official runs will show. The official development runs start from calibration on the commit that carries the fixes, and report how many final answers still name an agent.

**Result of round 3 (2026-12-12).** Z1 to Z3 built by Codex, a failing test first for each; laptop: 441 passed, 4 skipped, ruff clean. One Gemini Neon check, `reviews/2026-11-27-six-fixes/r31-neon-round3-wp1-runner.md`: Z1, Z2 and Z3 fixed; one LOW; verdict COMMIT. No further round without the owner's OK.

**KNOWN LIMIT from round 3**

- r31 LOW (checked against the code): for a candidate calibrated at 4096 whose base-fit probe fails at 4096 without a prompt overflow, a GPU residency failure at 8192 now moves on to 2048 and stops the run with "base-fit would lower context; full recalibration required before selection" instead of ruling the candidate out. The stop is loud and the operator recalibrates.

## Review trail

| Step | Status |
|---|---|
| Outside plan review 1 | r27 Gemini Neon, GO WITH CHANGES |
| Outside plan review 2 | r28 Codex (fresh session), GO WITH CHANGES |
| Resolve both reviews and record accepted amendment | done 2026-12-12: Amendments section (O1-O3, C1-C19) |
| Taskmaster 11 builds the reviewed amendment | built by Codex in two sessions; laptop: 364 passed, 3 skipped; ruff clean. Code review round 1: r29 Gemini Neon, COMMIT AFTER FIXES; see the Fix note |
| Code review round 2 | r30 Gemini Neon, COMMIT AFTER FIXES; two MEDIUM and three LOW recorded as known limits |
| Round 3 (owner OK 2026-12-12) | Z1 to Z3 built by Codex; r31 Gemini Neon, COMMIT; one LOW recorded as a known limit |
| Offline tests and repository checks | laptop: 441 passed, 4 skipped; ruff clean |
| Live check of commit `2c08b3a` on the rig (2026-12-12 09:27 to 09:32) | opt-in live model-load test passed; official smoke run, five questions, six arms: 90 calls, no errors, no retries |
| Owner decision on the three scoring findings (2026-12-14) | fix all three first; built and reviewed (r32, r33 Gemini Neon, COMMIT); see `2026-12-14-answer-scoring-fix-plan.md` |
| Development fit, selection, cache proof, and whole-arm timing | done on commit `eafd44d` on the rig, 2026-12-14 23:01 to 2026-12-15 00:30 MST (voice typing off 23:01:00, back 00:30:08); smoke, calibrate, select and time all ended `exit 0`. Selection, 50 development questions: llama3.2 42, qwen3.5-abliterated 4B 47, qwen3:8b 48, gemma3 4B 48; highest scorer qwen3:8b (tie with gemma3 broken by roster order); the headroom rule moved the base down to llama3.2 because the other three scored above 45/50. Timing, 50 questions per arm, correct and seconds per question: A 42, 1.8; A-best 48, 3.3; B3 43, 4.2; B5 46, 6.9; C 42, 8.4; D 35, 6.3; E 46, 15.2. No agent errors, no blank answers, no call errors; GPU check and cache check passed. Judge final answers in C and E: 50 of 50 each give an answer, none names an agent. Projection for the 200 test questions with B5 as the vote arm: 8,368 s (about 2 h 19 min), an upper bound; `stop_for_owner` false |
| Read-only check of the official numbers against the 12-12 trial (2026-12-15) | `RESULTS.md` agrees with `dev-decision.json` on every arm, and rescoring the saved replies reproduces the recorded scores. The trial (commit `50b9b78`, saved in `~/bench-diag-out` on the rig) used qwen3.5-abliterated 4B as the base (43/50 alone); this run used llama3.2, because qwen3.5-abliterated scored 47 and crossed the 45/50 headroom line. A, B3, B5, C and D are therefore not like-for-like with the trial; only A-best and E use the same models in both runs. The trial's qwen3.5-abliterated replies score 44 under today's scorer, so one point of that move is the scoring fix and the rest is run-to-run variation at temperature 0.7. Judge final answers that name an agent: trial C 15 of 50 and E 4 of 50; this run 0 and 0. Debate on llama3.2 scored 35 against 42 for llama3.2 alone: 10 questions right alone came out wrong after debate and 3 went the other way; in at least 7 of the 15 wrong questions a solver had the reference answer and a later step lost it. One of the 15 (reference 21, final answer "Ann's brother will be 21 years old in 3 years.") is a right answer written as a sentence with a second number, scored wrong. Findings only; nothing changed |
| Completed `dev-decision.json` reviewed by Ryan | pending |
| Taskmaster 23 wrapper readiness and integration check | pending |
| Ryan’s decision before the test run | pending |

