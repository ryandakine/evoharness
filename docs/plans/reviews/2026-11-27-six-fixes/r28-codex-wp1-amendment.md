Drift comes first. References below are to the [amendment](/home/osi/evoharness/docs/plans/2026-12-10-wp1-benchmark-amendment.md).

| Rank | Drift | What to change |
|---|---|---|
| MEDIUM | §1 replaces WP1’s fixed base and llama fallback with ranking, roster-order ties, repeated headroom fallback, and an all-four-above-90% stop. Ranking follows Ryan; the tie and stop rules are **needed additions**. | Distinguish Ryan’s decision from these implementation choices; describe A as the **development-selected, headroom-eligible comparator**, especially in the README conclusion. |
| MEDIUM | §7 expands Ryan’s “timing one whole arm” into complete development runs of every arm. This is **needed** for the proposed total-runtime estimate, but exceeds the quoted short-run scope. | State the workload explicitly: **1,050 nominal calls**, including selection and shared B3/B5 samples, before calibration, smoke checks, and retries. Do not describe the development stage as merely 200 quick calls. |
| MEDIUM | §§7 and “Order of work” add mandatory fresh approval from Ryan even when development passes and task 23 is ready. **Scope creep:** neither quoted decision requires this blanket stop. | Remove the unconditional approval gate; retain stops for failed feasibility checks or decisions outside the agreed protocol. |
| MEDIUM | Task 22’s measurements move after task 11 builds the runner. This is a **needed sequencing change**, but task 11 still depends on task 22 being complete. | Specify the Taskmaster dependency split; do not complete task 22 merely to unlock the build while its measurements remain outstanding. |
| LOW | §2 adds 512 output tokens, allowed context sizes, a margin, serial execution, residency checks, and credential-free local execution. These are **needed specifications** of preconditions 1–2 and the standing credential restriction. | Mark 512 as an unvalidated setting; report development truncation rates before freezing it. The owner did not select this limit. |
| LOW | §§3–6 add retry limits, whole-question failure semantics, terminal-outcome persistence, an attempt observer, and corrected solver pre-runs. These are **needed** implementations of preconditions 3–6. | Keep these requirements; distinguish proposed work from existing helper behavior. |
| LOW | §4 narrows “each agent’s reply” to harness-visible accepted text, excluding rejected content and discarded reasoning. This is a **needed clarification** of precondition 4. | Preserve that qualification beside the output schema, so “replies saved” never implies raw provider responses. |
| LOW | §8 adds executing-commit, dataset, sample-policy, timeout/retry identity, manifests, and clean-code requirements. These are **needed** for reproducible caches and measurements. | Preserve the identity requirements; the executing commit must include the task 20 fixes. |

Cut the repeated eight “Changes to WP1” sections, consolidate “What it could break” into the limitations list, and remove the preparation-only administrative exclusions, line-count estimates, and duplicated status checklist. None is an additional precondition. Keep one owner-decision list, eight requirements with acceptance checks, and the execution order.

The remaining findings, ranked:

- **HIGH — Restore the missing numeric-scoring and voting contract.** §1 specifies numeric scoring for selection but never explicitly requires `scorer=numeric_match` throughout or `vote_key=numeric_key` for B3/B5; [fitness.py](/home/osi/evoharness/src/evoharness/fitness.py:106) defaults to raw-string voting, and the probe turns a numeric majority into a wrong answer. Incorporate the already-required [WP4 F3 runner guards](/home/osi/evoharness/docs/plans/2026-11-27-wp4-fix-plan-v2.md:55), use the same solo instruction for A and B, and test formatted answers through the actual runner.
- **HIGH — Replace the wrapper assertion with evidence of supervision.** [Line 294](/home/osi/evoharness/docs/plans/2026-12-10-wp1-benchmark-amendment.md:294) accepts a marker or manually supplied flag; its proposed rejection test can pass while unsupervised test execution remains possible. Require a live task-23 supervisor associated with this run, and reject a bare flag, stale marker, and dead supervisor.
- **MEDIUM — Define identical initial model-residency conditions for measured arms.** [Lines 271–275](/home/osi/evoharness/docs/plans/2026-12-10-wp1-benchmark-amendment.md:271) specify timer boundaries without explicitly resetting residency after calibration, selection, or preceding arms; fresh inference caches do not imply unloaded models. Require the same unloaded starting condition and include each arm’s load in its timer, including every candidate pass eligible to supply A.
- **MEDIUM — Test failure handling through both real execution paths.** [Line 157](/home/osi/evoharness/docs/plans/2026-12-10-wp1-benchmark-amendment.md:157) should require injected failures through both voting and `run_genome`: the probe shows voting raises bare `TimeoutError`, while graph execution raises `AgentError` with that cause. Testing only fabricated `AgentError` objects could leave B3/B5 aborting instead of producing zero-score rows.
- **MEDIUM — Make the node-cache acceptance test resistant to response-cache masking.** [Lines 256–265](/home/osi/evoharness/docs/plans/2026-12-10-wp1-benchmark-amendment.md:256) must assert actual node hits independently, preferably with the response cache disabled for that check; my incorrectly numbered pre-run still produced only eight new provider calls and identical answers because response-cache hits concealed sixteen node misses.
- **MEDIUM — Qualify the existential “any swarm” conclusion statistically.** WP1 retains several individual paired comparisons; choosing whichever interval excludes zero does not provide a family-wide confidence statement. Prespecify multiplicity handling for a confirmatory “any swarm wins” claim, or label those comparisons exploratory.

Selection on the 50 development questions does not itself contaminate the untouched test comparison. Reusing the selected solo pass makes its development score a selection result, not independent evidence of superiority. The headroom rule deliberately weakens the comparator when triggered; Ryan authorized that tradeoff, so the correction is qualified conclusions—not silently changing his rule.

I found no material contradiction in the amendment’s descriptions of the current node-cache key, retry accounting, missing response metadata, model roster, or absence of provider seeding. The probe results below distinguish those existing behaviors from the unbuilt runner.

Read-only probes ran with `.venv/bin/python -B`, in-memory backends, and mocked provider responses:

```text
preserve_indices=True: pre_calls=24, assembly_provider_calls=8, assembly_executor_calls=8, assembly_response_hits=0, direct_outputs_equal=True, replay_provider_calls=0
preserve_indices=False: pre_calls=24, assembly_provider_calls=8, assembly_executor_calls=24, assembly_response_hits=16, direct_outputs_equal=True, replay_provider_calls=0
vote=default: answer='7', score=0.0
vote=numeric_key: answer='$18', score=1.0
vote_failure=TimeoutError, cause=NoneType
genome_failure=AgentError, cause=TimeoutError
retry_probe: provider_attempts=2, executor_calls=1, cache_misses=1, waits=[1.0], finish_reason_saved=False
sample_ids_change_provider_request=False
missing_usage=ValueError, provider_attempts=1
```

The first targeted test invocation encountered sandbox errors in three temporary-file tests:

```text
Ran 98 tests in 2.944s

FAILED (errors=4)
```

Those persistence checks are **not checked (refused)**: the sandbox provided no writable temporary directory. Excluding those three tests:

```text
Excluded 3 tests requiring temporary files (read-only sandbox).
----------------------------------------------------------------------
Ran 95 tests in 2.827s

OK
```

Live GPU residency, context fit, and timing: **UNVERIFIED: could not run**. The supplied disk sizes cannot establish whether the 9B model fits entirely on the 8 GB card with runtime allocations; this review cannot certify either fit or impossibility. No model calls or repository changes were made.

GO WITH CHANGES

