UNVERIFIED: could not run

## 1. Drift against Ryan's words, r13, and Task 20 v3

- **Conditional drop clauses for F2 and F3 (rewording / potential drop — scope-violating drift):** Ryan said `"to all four"`, chose `"a"` (honor `extra_params`, checks read the number really sent), and accepted the conflict-error rule. Both bugs are visible by inspection in `APIBackend._settings`, `_output_limit`, and `_once` regardless of LiteLLM version. Allowing the builder to drop F2 or F3 if a LiteLLM 1.110.2 wire reproducer behaves differently violates Ryan's decision (and for F3, would drop the fix in the exact case where LiteLLM ignores `extra_params` in favor of the default `512`).
- **Cache fingerprint version bump in F1 (addition — needed):** Not explicitly named by Ryan, but directly required by r13's `cached='SECRET'` finding plus v3's rule that the append-only cache file is never rewritten. Without invalidating pre-fix API cache keys, previously persisted tag-free leaked replies stay live hits.
- **Omitted-argument sentinel in `APIBackend.__init__` for F3 (addition — needed):** Strictly required to distinguish omitted `max_tokens` (honor `extra_params`) from explicit `max_tokens=512` (conflict error with `extra_params={"max_completion_tokens": 40}`).
- **Sending a single output-limit alias in F3 (addition — partially needed, over-specified):** Omitting the implicit default `max_tokens` when `extra_params` sets an alias is needed (r13: "Normalize output-limit aliases before sending and checking"). Collapsing equal explicit duplicates is reasonable to avoid duplicate-parameter rejection, **but** the plan's global fixed priority (`max_completion_tokens` > `num_predict` > `max_tokens`) is unsafe across providers (see HIGH #2).
- **Two-round code review workflow (addition — minor process creep):** Ryan's standing rule specifies "a review of the fix"; the plan adds a pre-commit round (Gemini Neon) plus a post-commit round (Codex).
- **`extra_params` handling of `None` values (rewording / contradiction):** The plan says both "`None` means omission" (which would fall back to default `512` for `extra_params={"max_tokens": None}`) and "Preserve the existing no-limit behavior when no numeric override exists" (currently `params.setdefault("max_tokens", 512)` leaves `extra_params={"max_tokens": None}` as `None`).

## 2. Ranked findings

### HIGH

1. **Drift — F2 and F3 must not be droppable.** `APIBackend._once` literally checks `model.num_ctx` (ignoring `extra_params["num_ctx"]`) and `APIBackend._settings` / `_output_limit` literally inject default `max_tokens=512` and read `max_tokens` first; if LiteLLM 1.110.2 gives `max_tokens` precedence over `max_completion_tokens` on `ollama_chat/`, there will be no wire/check mismatch because `extra_params` was silently overridden, yet the plan would drop F3.
   - Change: Remove the "drop that item's implementation" gates for F2 and F3; require both fixes and conflict checks unconditionally, and treat baseline reproduction as evidence of which failure mode occurs on 1.110.2.

2. **Fix breaks non-Ollama providers — global alias preference order `max_completion_tokens` > `num_predict` > `max_tokens`.** For `APIBackend(max_tokens=40, extra_params={"num_predict": 40})` called on `openai/x`, stripping `max_tokens` and sending `num_predict=40` sends an Ollama-only parameter to OpenAI (either rejected or dropped by LiteLLM so no limit is enforced on the wire while `_output_limit` still reads `40`); similarly, sending `max_completion_tokens` to `ollama_chat/` when both `max_tokens` and `max_completion_tokens` were given relies on unverified LiteLLM 1.110.2 mapping.
   - Change: Make equal-alias selection provider-aware (`num_predict` only eligible for Ollama models; never strip `max_tokens` in favor of `num_predict` on non-Ollama), decide whether `num_predict` in `extra_params` counts as an effective output limit for non-Ollama models, and add an `openai/x` wire test alongside `ollama_chat/`.

### MEDIUM

3. **Error of fact + scope leak in F2 — `APIBackend._once` does not currently scope `num_ctx` checks to `ollama_chat/`.** The plan says "Keep this enforcement scoped to `ollama_chat/`", but `APIBackend._once` only checks `model.num_ctx is not None`; because `_settings` copies `self.extra_params` for all providers, switching `_once` to `params.get("num_ctx")` without adding an explicit `model.name.startswith("ollama_chat/")` guard will run Ollama context exhaustion on `openai/x` and `ollama/x`.
   - Change: Explicitly require adding `model.name.startswith("ollama_chat/")` to the `_once` generation-exhaustion check and add a negative test with `extra_params={"num_ctx": 512}` on `openai/x`.

4. **Unnamed breakage risk in F1 — valid multi-block `<think>` replies over HTTP.** Task 20 v3 C1 requires two valid blocks (`<think>a</think>mid<think>b</think>ok`) to succeed; if LiteLLM 1.110.2 splits from the first `<think>` to the last `</think>`, `reasoning_content` will contain `</think>mid<think>` and F1's guard will reject a valid multi-block reply.
   - Change: Add `<think>a</think>mid<think>b</think>ok` to `test_http_nested_thinking_is_rejected` (or the HTTP preservation cases) to verify LiteLLM 1.110.2 behavior and record it as a known limit if LiteLLM's greedy split triggers rejection.

5. **Edge-case crashes and false positives in F2/F3 — `bool`, non-int, non-positive, and `None` values in `extra_params`.** In Python `isinstance(True, int)` is `True` (`True == 1`), so `extra_params={"num_ctx": True}` triggers `PromptTooLong` on any length-limited/empty reply, `extra_params={"num_ctx": "512"}` raises `TypeError` in `_once` *after* the provider call, and the plan leaves contradictory behavior for `extra_params={"max_tokens": None}` (and whether `None`-valued alias keys are stripped from `params`).
   - Change: Specify that `num_ctx` and output-limit values in `extra_params` must validate `isinstance(v, int) and not isinstance(v, bool) and v > 0` (raising `ValueError` before request on invalid non-`None` values), resolve the `extra_params={"max_tokens": None}` rule explicitly, and strip `None`-valued alias keys before sending.

6. **Test can pass while bug remains — `test_equal_output_aliases_send_one_limit` on the Ollama wire.** LiteLLM maps both `max_tokens=40` and `max_completion_tokens=40` into the single JSON field `options.num_predict: 40` on `/api/chat`, so a wire-only assertion on `ollama_chat/` passes on `cfa1383` even when `APIBackend` passes both aliases to `litellm.completion`.
   - Change: Assert the single-alias requirement on the `params` dict passed to `_completion` (or returned by `_settings`) and separately verify wire serialization on both `ollama_chat/` and `openai/`.

7. **Test can pass while bug remains / flaky fixture — `test_live_generation_context_exhaustion_raises_prompt_too_long`.** Asserting only `PromptTooLong` cannot distinguish generation exhaustion (`shift:false`) from prompt-size overflow, and omitting `temperature=0` leaves llama3.2 at `APIBackend`'s default `0.7` where the count-to-400 prompt is non-deterministic.
   - Change: Pass `temperature=0` explicitly in the live generation test and assert `"during generation"` in the `PromptTooLong` message as well as zero retry sleeps.

8. **Unnamed behavior details in F3 — `self.max_tokens` attribute value and conflict-check timing.** Existing callers or tests inspecting `backend.max_tokens` are not addressed (the sentinel must not leak onto `self.max_tokens`), and the plan does not state whether output-limit conflicts raise in `APIBackend.__init__` (matching the existing `protected` check) or in `_settings` (changing how unit tests wrap `assertRaises(ValueError)`).
   - Change: Specify what `self.max_tokens` holds when omitted (e.g. `512` when no alias is given, or the resolved value, never the sentinel) and state explicitly whether output-limit conflict checks run in `__init__` or `_settings`.

### LOW

9. **Test-stub detail in F3 & F1 HTTP tests.** `chat_ok` in `tests/test_ollama.py` has no Ollama `message.thinking` field (needed for `ThinkingExhausted` on `/api/chat`, as distinct from OpenAI's `reasoning_content`), and `test_http_nested_thinking_is_rejected` will sleep ~18s across 6 subtests if `sleep` is not injected.
   - Change: Specify extending `chat_ok` with an optional `thinking` field for `/api/chat` reasoning tests and injecting a no-op/recording `sleep` in all HTTP retry tests.

10. **Fingerprint construction detail in F1 & F3.** Inserting a policy-version key directly into `settings` risks collision with `extra_params`, and hashing the omitted-argument flag would split cache keys between omitted `max_tokens` and explicit `max_tokens=512`.
    - Change: Hash the policy version outside the `settings` dict (e.g. `{"policy": 2, "settings": settings}`) and confirm omitted `max_tokens` and explicit `max_tokens=512` produce the same fingerprint.

11. **Unverified claims about unpasted files.** The plan states `cli.py` is the sole production caller of `APIBackend`, `run_react_node` routes final synthesis through `complete_messages`, and `run_genome` wraps terminal failures in `AgentError` naming agent and model; none of those files were pasted, so those claims could not be checked here.
    - Change: Keep the planned executor and ReAct tests mandatory so those assumptions are proven at build time rather than assumed.

VERDICT: GO WITH CHANGES
