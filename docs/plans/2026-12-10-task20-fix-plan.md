# Task 20 fix plan — thinking isolation and effective limits

Date: 2026-12-10  
Repository: `/home/osi/evoharness`  
Branch: `plan/benchmark-mixed-committee`  
Baseline: `cfa1383`; original implementation: `da4c0c5`  
Status: plan reviewed (r22); amendments at the end win; build tracked as Taskmaster 24.

## Contract and evidence

Ryan’s original request was: “Task 20: stop thinking [text reaching later ag]ents and enforce the local models' context limit. Plan and review first.”

This plan addresses all four findings from [r13](reviews/2026-11-27-six-fixes/r13-codex-code-da4c0c5.md), as Ryan requested, before the benchmark. The governing contract is [Task 20 v3](2026-11-29-task20-thinking-context-v3.md), with its later amendments taking precedence.

Ryan’s decisions:

- Malformed split-off thinking discards the reply and follows the existing empty-reply retry path. Exhaustion fails with the agent and model identified.
- Limits supplied through `extra_params` are honored; checks use the limits actually sent.
- Two explicit, different settings for the same limit are an error. A default is not an explicit setting.

The supplied 2026-12-10 probe confirms F1 through real `litellm.completion` on LiteLLM 1.110.2 for `ollama_chat/x`, `ollama/x`, and `openai/x`. LiteLLM splits malformed nested thinking into apparently usable content and malformed `reasoning_content`; the current backend returns the synthetic `SECRET` markers.

F2 and F3 were reported by r13 but were not re-run on 2026-12-10. Each remains **UNVERIFIED on the current runtime** until the builder writes and runs its reproducer. If either cannot be reproduced, record the test, version, and result, drop that item’s implementation, and explain the disposition in the review trail.

Repository inspection confirmed the branch and HEAD above and the absence of `EVOHARNESS_OLLAMA` tests. No tests or probes were run while drafting this plan. The supplied baseline is 246 passing tests today. Existing Taskmaster changes and untracked review files must remain untouched during implementation except for the separately authorized Taskmaster step.

## Numbered fixes

### 1. F1 — Reject malformed split-off thinking before accepting content

**Change**

In `src/evoharness/llm.py`, `APIBackend._once`, inspect `message.reasoning_content` immediately after reading the message. If it is a string containing an opening or closing exact think tag, in any case, discard the entire reply and raise the existing transient `EmptyResponse` with a message such as:

> model API returned malformed thinking; reply discarded

Reuse `_THINK_TAG`. Do not include the response body or reasoning in the error.

This guard runs before constructing a `Response`, accepting tool calls, or classifying context/output exhaustion. It applies even when content looks valid, tool calls are present, or token usage reaches a limit. Ryan chose the empty-reply retry path for this condition.

Keep ordinary untagged `reasoning_content`, valid thinking in raw content, and the existing raw-content stripper behavior unchanged. `complete_messages` already retries `EmptyResponse`; its default two retries mean three attempts. `run_genome` already wraps terminal failures in `AgentError`, identifying the agent and model.

**ReAct and cache paths**

- `run_react_node` obtains every reply, including final synthesis, through `complete_messages`. The backend guard prevents a malformed reply from entering its messages or invoking its tools. Add coverage; no executor rewrite is needed.
- `CachedBackend.complete` stores only after its inner call succeeds. Rejected attempts must create neither an in-memory entry nor a persisted line. A later valid retry may be cached.
- Existing API cache entries can contain tag-free leaked content, with no saved `reasoning_content`. Re-stripping cannot detect that history. Add a fixed response-policy version to the data hashed by `APIBackend.fingerprint`, outside the request settings sent to LiteLLM. This makes old API cache keys miss without rewriting the append-only cache.
- Preserve cache behavior for backends without an API fingerprint. Preserve ordinary cache hits, reloads, repricing, and credential-free hits under the new fingerprint.

**What it could break**

Legitimate reasoning that quotes exact think tags will now be rejected; this follows Ryan’s rule. Persistent malformed replies consume the existing retry allowance. Existing API caches incur a one-time miss because their safety cannot be established from stored text.

**Tests**

Add to `tests/test_thinking.py`, with HTTP coverage in `tests/test_ollama.py`:

- `test_split_reasoning_tags_retry_then_empty_response`: opening, closing, and mixed-case tags with usable content; assert three attempts, transient `EmptyResponse`, and “malformed thinking” in the error. Include tool calls and usage at an exhaustion boundary to pin the guard’s priority.
- `test_split_reasoning_retry_recovers_without_forwarding_rejected_reply`: malformed response followed by a valid answer; only the valid answer reaches the judge and `RunResult.outputs`.
- `test_split_reasoning_terminal_error_names_agent_and_model`: run through the executor; assert `AgentError`, the agent/model identity, and an `EmptyResponse` cause.
- `test_split_reasoning_react_never_appends_or_executes_rejected_reply`: exercise normal turns and final synthesis; rejected content never reaches subsequent messages and rejected tool calls never execute.
- `test_split_reasoning_is_never_cached`: exhausted malformed responses leave no cache entry or persisted line; valid recovery persists only the accepted reply.
- `test_pre_fix_api_cache_entry_is_not_reused`: seed a persisted entry using the pre-fix fingerprint algorithm and tag-free leaked text; assert a miss and a fresh safe answer.
- `test_http_nested_thinking_is_rejected`: real LiteLLM parsing of both supplied nested examples on all three routes. Extend the existing HTTP stub minimally to serve `/api/generate` as well as chat responses.

These regression cases must fail on `cfa1383` before the production change. Use HTTP responses or `_completion` message objects carrying both `content` and `reasoning_content`; LiteLLM `mock_response` bypasses the parser.

Preservation cases may already pass: valid `<think>a</think>ok` returns `ok`; unterminated raw thinking stays an empty reply; ordinary untagged reasoning is ignored; valid tool-only replies remain accepted. Assert absence of the synthetic `SECRET` markers, not merely absence of tags.

### 2. F2 — Check the effective `num_ctx`

**Reproduction gate**

First add `test_extra_params_num_ctx_exhaustion_is_not_retried` in `tests/test_ollama.py`. Use real LiteLLM and the HTTP stub:

- `ModelSpec.num_ctx` unset.
- `extra_params={"num_ctx": 512}`.
- Explicit output limit 700.
- Response: 39 prompt tokens, 473 output tokens, partial text, finish reason `length`.

Assert wire `options.num_ctx == 512`, `PromptTooLong`, one model request, and no retry sleep. The reported failure is successful return of partial text. Record the failing result on `cfa1383` before changing production code. If it does not reproduce, record and drop F2’s implementation.

**Change**

In `src/evoharness/llm.py`:

- `APIBackend._settings`: for `ollama_chat/`, accept `num_ctx` from either `ModelSpec` or `extra_params`. If both explicitly supply different numeric values, raise `ValueError` before a request. Equal values are allowed. Do not silently overwrite a conflicting extra parameter.
- `APIBackend._once`: use the effective `params["num_ctx"]` for the existing generation-exhaustion condition and error message. Keep this enforcement scoped to `ollama_chat/`.
- Retain the existing output-limit exception to context exhaustion: reaching the requested output limit alone must not become `PromptTooLong`.

The fingerprint already derives from `_settings`, so it must reflect the same effective context sent to the provider.

**What it could break**

Calls that relied on silent precedence between two different explicit context sizes will fail before inference. Calls previously returning context-truncated partial text will fail with `PromptTooLong`, as intended.

**Tests**

Alongside the reproducer:

- `test_conflicting_explicit_num_ctx_fails_before_request`: different values in `ModelSpec` and `extra_params`; assert `ValueError` and zero requests. This must fail on `cfa1383`.
- `test_effective_num_ctx_controls_empty_reply_classification`: the same 39/473/512/700 boundary with empty content and ordinary reasoning; assert one `PromptTooLong`, not transient retries. This must fail on `cfa1383`.
- `test_equal_num_ctx_sources_share_request_and_fingerprint`: equal explicit values are accepted and agree with the equivalent single-source request.
- Retain coverage for a larger context succeeding and an ordinary output-limit stop remaining valid.

The last two are preservation checks and need not fail on the baseline.

### 3. F3 — Normalize the effective output limit without treating defaults as explicit

**Reproduction gate**

First add `test_extra_output_limit_beats_implicit_default_on_wire` in `tests/test_ollama.py`. Omit the constructor’s `max_tokens`; supply `extra_params={"max_completion_tokens": 40}`. Return empty content, ordinary reasoning, and 40 completion tokens.

Assert the serialized limit is 40 and the result is one non-transient `ThinkingExhausted`, with no retry sleep. Record the failing baseline result. If the reported wire/check mismatch cannot be reproduced on the installed LiteLLM, record and drop F3’s implementation.

**Change**

In `src/evoharness/llm.py`, adjust `APIBackend.__init__`, `_settings`, and `_output_limit` locally.

The current signature defaults `max_tokens` to 512 and stores only its value. Once constructed, omitted `max_tokens` and explicitly supplied `max_tokens=512` are indistinguishable. Comparing the value with 512 cannot solve this.

Use a private omitted-argument sentinel and a small explicitness flag. Preserve the effective default of 512 when no output setting is supplied. Preserve `max_tokens=None` as omission of the constructor’s output limit.

Resolve `max_tokens`, `max_completion_tokens`, and `num_predict` before sending the request:

- An explicit alias in `extra_params` replaces the implicit 512 default.
- An explicit numeric constructor value participates in conflict checking, including explicit 512.
- Different explicit numeric values for the same output limit raise `ValueError` before a request.
- Equal explicit values are accepted.
- `None` means omission, not a conflicting number. Preserve the existing no-limit behavior when no numeric override exists.
- Send one effective output-limit alias. Prefer a supplied alias in the fixed order `max_completion_tokens`, `num_predict`, then `max_tokens`; otherwise use the constructor/default `max_tokens`. Remove redundant aliases rather than relying on LiteLLM precedence.
- `_output_limit` reads that resolved request. Context exhaustion, thinking exhaustion, and fingerprinting therefore use the same limit that is sent.

Do not add a settings class or general normalization framework. Do not redefine provider-specific special-value semantics in this fix.

The sole production caller is `cli.py`, which passes its own parsed limit and exposes no `extra_params` input. Its current 1024 default and `omit` behavior need no change.

**What it could break**

Ambiguous calls that previously relied on alias precedence will now fail. Constructor signature introspection will see the omitted-argument sentinel instead of literal 512, while normal omitted-argument behavior stays 512. Alias removal must preserve the chosen provider request field; verify this on the wire.

**Tests**

Add focused cases in `tests/test_api.py`, `tests/test_thinking.py`, and the existing wire tests:

- `test_extra_output_limit_beats_implicit_default_on_wire`: cover both `max_completion_tokens=40` and `num_predict=40`; assert the sent limit and one `ThinkingExhausted`. Each reproduced failing variant must be red on `cfa1383`.
- `test_explicit_512_conflicts_with_extra_output_limit`: explicit constructor 512 plus explicit alias 40 raises before inference; omitted constructor plus alias 40 succeeds. The conflict assertion must fail on `cfa1383`.
- `test_different_explicit_output_aliases_are_rejected`: cover constructor/extra and extra/extra conflicts, including `extra_params.max_tokens`. Must fail on `cfa1383`.
- `test_equal_output_aliases_send_one_limit`: equal duplicates send one alias and use that limit for classification. The single-alias assertion must fail on `cfa1383`.
- `test_effective_output_limit_prevents_false_context_exhaustion`: context and output both fill, with the output limit supplied through an alias; classify as output exhaustion rather than context exhaustion. Pin a reproduced baseline failure.
- Preservation checks: default 512, explicit `None` without an override, explicit `None` with an alias, ordinary output-limit stops, and fingerprints reflecting resolved settings.

### 4. F4 — Add the three promised opt-in live tests

**Change**

Add a small `LiveOllama` test class in `tests/test_ollama.py`. Gate it behind `EVOHARNESS_OLLAMA=<base>` and the existing LiteLLM availability check. Without the variable, collect all three tests and skip them. When explicitly enabled, connection errors and unexpected responses must fail rather than silently skip.

Use `ollama_chat/llama3.2:latest`, a bare `APIBackend`, and no response cache:

- `test_live_oversized_prompt_raises_prompt_too_long`: approximately 1500 words at `num_ctx=512`; assert `PromptTooLong`.
- `test_live_generation_context_exhaustion_raises_prompt_too_long`: C2’s count-to-400 prompt, `num_ctx=512`, output limit 700; assert `PromptTooLong` for generation exhaustion with `shift:false`.
- `test_live_small_prompt_succeeds`: a short prompt at `num_ctx=4096`, with a modest output limit; assert nonempty content and valid usage.

Retain `truncate:false` and `shift:false`. Use the existing injectable retry sleep to assert overflow is not retried. If the generation fixture stops naturally before filling the window, the test has not demonstrated the contract: record that failure and resolve the fixture without weakening the assertion.

**What it could break**

Default offline runs gain three skips only. Live results depend on the installed model and Ollama version. Record those versions and actual results.

**Baseline gap and execution**

These tests are absent on `cfa1383`. Record that selecting their three node IDs fails because they do not exist. Newly added live tests may pass against unchanged production code; do not manufacture a behavioral failure for a missing-coverage finding.

Run all three once against the rig through an SSH tunnel, pointing `EVOHARNESS_OLLAMA` at its loopback endpoint. Use the small llama3.2 model reported to answer in about three seconds; this is not a timing assertion. Reuse the known rig connection details without printing credentials.

## Verification and completion gates

After the reviewed plan is recorded in Taskmaster, write the regression tests before each production change. Preserve failing baseline evidence for F1 and every retained F2/F3 reproducer. Keep reproduction failures distinct from fixture or environment failures.

After implementation, run:

```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
```

The supplied pre-fix baseline is 246 passed; record the actual post-fix totals, including three live-test skips when the opt-in variable is absent.

Re-run the fake-server probe through real `litellm.completion` on installed LiteLLM 1.110.2 for all three routes:

| Server content | Required outcome |
|---|---|
| `<think>outer<think>inner</think>SECRET` | Retry, then malformed-thinking `EmptyResponse`; no returned marker |
| `<think>o<think>i</think>mid</think>SECRET2` | Same |
| `<think>a</think>ok` | `ok` |
| `<think>never closed SECRET3` | Existing empty-reply behavior; no returned marker |

Also verify no synthetic marker reaches judge prompts, ReAct messages, run outputs, or newly written cache entries. Run F4 through the SSH tunnel and record all three results. A skipped live run is not completion of F4.

The benchmark remains blocked until retained fixes, live coverage, and the review path are complete. This plan does not repeat or alter the accepted approximately 127-second mixed-team run.

## Review path

Follow Ryan’s standing order: fix plan → plan review → Taskmaster → build → review of the fix.

1. **One outside plan review:** assess this document against v3, r13, and Ryan’s decisions. Fold corrections into this plan before Taskmaster and implementation.
2. **Code review round 1 — Gemini Neon, before commit:** review the completed diff, failing-test evidence, and verification results. Resolve findings within this scope and verify the changes before Claude handles the commit.
3. **Code review round 2 — Codex, after commit:** verification-only against the reviewed plan, first-round findings, and committed diff. Hard cap: two code-review rounds. No automatic third round or scope expansion. Unresolved material findings keep the benchmark blocked and return to Claude/Ryan for disposition.

Claude handles saving, review coordination, Taskmaster, commits, and any ledger or publication actions. This planning pass performs none of them.

## Estimated changed lines

Approximately **250–340 added or modified lines**, excluding this plan:

- `src/evoharness/llm.py`: 50–75 lines.
- Existing thinking, API, and Ollama test files: 200–265 lines, including live tests and minimal HTTP-stub extensions.

No executor, CLI, model-file, or cache-format rewrite is planned. Dropped F2/F3 items reduce the estimate.

## KNOWN LIMITS

- r14 #1: `cli._model_from` still lacks the mixed-model path’s complete `num_ctx`/`think` validation; shared validation is outside this fix.
- r14 #2: only exact case-insensitive `<think>` and `</think>` tags are recognized; nonstandard tags remain unsupported.
- r14 #3: non-Ollama endpoints resolved through provider environment variables are not fully represented in cache identity; the F1 version bump does not change routing.
- r14 #4, labeled INFO in the review: tag-splicing input can make stripping non-idempotent; the reported second pass fails closed, and the stripper is unchanged.

- r23 LOW: `extra_params={"num_predict": N}` on a non-Ollama route removes the implicit 512 default and is not counted as a limit, so that call has no output cap.
- r23 LOW: an explicit `None` for `num_ctx` or an output limit in `extra_params` gives a different cache fingerprint from leaving it out (one extra cache miss, no wrong answer).
- r23 LOW: `test_extra_params_num_ctx_is_ignored_off_ollama_chat` sits in the `Fingerprint` test class.
- Built differently from A7: a conflict involving `num_predict` raises in `_settings`, not `__init__`, because it needs the model route. Still before any request.

## Not in this fix

- Benchmark execution, model selection, performance tuning, or reopening the accepted timing result.
- Service/dictation wrappers, universal context defaults, new CLI options, or provider-routing redesign.
- LiteLLM upgrades or parser patches.
- Raw thinking retention, cache-file rewriting, or new response metadata.
- General validation cleanup, refactors, new abstractions, or unrelated r14 follow-ups.

## Amendments after the plan review (2026-12-10) — these win over the text above

Source: Gemini Neon plan review, `reviews/2026-11-27-six-fixes/r22-neon-task20-fix-plan.md`, verdict GO WITH CHANGES. All eleven findings are answered here.

**A1. F2 and F3 are not droppable (r22 #1).** Ryan said all four. The "drop if it does not reproduce" clauses above are void. The builder still writes each reproducer first; its result on `cfa1383` is recorded as evidence of how the fault shows on LiteLLM 1.110.2, and the fix and its conflict check are built either way.

**A2. F3 is simpler than written above: no alias reordering, no alias removal (r22 #2, #6).** The rule is:
- If `extra_params` holds any of `max_tokens`, `max_completion_tokens`, `num_predict`, the implicit 512 default is not added. An explicit constructor `max_tokens` is still sent.
- Two explicit numeric values that differ (constructor vs `extra_params`, or two keys inside `extra_params`) raise `ValueError`. Equal duplicates are accepted and sent as given; nothing is stripped or renamed.
- `_output_limit` returns the one effective number. `num_predict` counts as an output limit only for `ollama/` and `ollama_chat/` models; on any other route it is passed through untouched and ignored by the checks.
- The "send one effective alias" bullet and `test_equal_output_aliases_send_one_limit` are deleted. In their place: `test_equal_output_aliases_are_accepted` asserts on the `params` dict handed to `_completion`, not on the wire. Add one `openai/x` case to the F3 tests so a non-Ollama route is covered.

**A3. F2 scope (r22 #3).** The effective context size is `ModelSpec.num_ctx` when set (behaviour unchanged, any route), otherwise `extra_params["num_ctx"]` only when the model name starts with `ollama_chat/`. Add `test_extra_params_num_ctx_is_ignored_off_ollama_chat`: `extra_params={"num_ctx": 512}` on `openai/x` with a length-stopped reply at 512 total tokens returns normally.

**A4. Multi-block replies (r22 #4).** Probed 2026-12-10 on LiteLLM 1.110.2, all three routes: `<think>a</think>mid<think>b</think>ok` arrives as content `mid<think>b</think>ok`, reasoning `a`, and evoharness returns `midok`. The F1 guard does not fire. Add this string to the HTTP tests as a preservation case (expected `midok`).

**A5. Validation (r22 #5).** A `num_ctx` or output-limit value in `extra_params` must be `None` or a positive `int` that is not a `bool`; anything else raises `ValueError` before any request. `None` for an output-limit key means "send no limit" (today's behaviour: the 512 default is not applied over it) and is not a conflict with anything.

**A6. Live generation test (r22 #7).** `test_live_generation_context_exhaustion_raises_prompt_too_long` passes `temperature=0` and asserts the message contains "during generation" and that no retry sleep happened.

**A7. Where things live (r22 #8).** `self.max_tokens` never holds the sentinel: it is 512 when omitted, with a separate private flag for "was explicit". Output-limit conflicts and A5 validation raise in `APIBackend.__init__`, next to the existing protected-keys check. The `num_ctx` conflict raises in `_settings`, because it needs the model.

**A8. Test stub and fingerprint (r22 #9, #10).** The HTTP stub's chat reply gains an optional `thinking` field; every HTTP retry test injects a recording no-op `sleep`. The response-policy version is hashed outside the settings dict (`{"policy": 2, "settings": settings}`), and omitted `max_tokens` and explicit `max_tokens=512` with no alias must give the same fingerprint (test: `test_omitted_and_explicit_default_share_a_fingerprint`).

**A9. Unpasted-file claims (r22 #11).** No change: the executor and ReAct tests in F1 stay mandatory and prove them at build time.

**Not changed (r22 drift note on two code reviews).** The Neon review before the commit is Ryan's standing rule for this repo; the Codex review after it is the review of the fix. Two rounds, hard cap.

## Review trail

| Item | Status |
|---|---|
| Governing Task 20 v3 contract | Read; later amendments take precedence |
| r13 review | FIX FIRST; four findings covered here |
| r14 review | PUSH; four listed observations retained under KNOWN LIMITS |
| 2026-12-10 F1 HTTP probe | Confirmed by the orchestrating session on LiteLLM 1.110.2 (all three routes); not re-run by the plan writer |
| Outside plan review | r22 Gemini Neon, GO WITH CHANGES; all 11 findings answered in the Amendments section |
| Taskmaster entry after plan review | Taskmaster 24 |
| F1 failing regression evidence | new tests against the old `llm.py`: 86 failed (2026-12-10) |
| F2 reproducer and retain/drop decision | reproduced on the old code; fix kept |
| F3 reproducer and retain/drop decision | reproduced on the old code; fix kept |
| Implementation and full pytest/ruff verification | built by Codex; laptop: 274 passed, 3 skipped, 418 subtests; ruff clean |
| Post-fix fake-server probe | LiteLLM 1.110.2, three routes: both nested cases rejected as malformed thinking; `ok` and `midok` preserved |
| Three live tests through rig SSH tunnel | 3 passed, Ollama 0.32.5, `llama3.2:latest`, 11.7 s |
| Gemini Neon code review before commit — round 1 | r23: COMMIT, no HIGH or MEDIUM; three LOW recorded under KNOWN LIMITS |
| Claude-managed commit | 36cf10a, local |
| Codex verification-only review after commit — round 2 | r24: PUSH; all four r13 findings fixed; one LOW (no fingerprint assertion for output-limit aliases, behaviour correct by probe) kept as a known limit. Its sandbox could not run the full suite. Review rounds closed. |
| Benchmark readiness | Task 20 fix done; benchmark still waits on Taskmaster 22 |

