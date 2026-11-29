## 1. Drift

### Dropped, weakened, or declined vs. Task 20, r15, and r17

- **"Decide benchmark feasibility" (Task 20, r15 #5, r17 #5) is punted out of Task 20 with no tracked gate.** Moving benchmark config/timing out of the code-fix task makes sense structurally, *but* v2's only mechanism is an 8-point prose list of "Preconditions on Task 11" plus a `11 -> 20` dependency. WP1 in `docs/plans/2026-11-27-six-fixes.md` still contradicts Ryan's 2026-11-29 decision (`qwen3:8b` base, broken abliterated models in Arm E), and no Taskmaster task tracks the WP1 amendment or the whole-arm feasibility check.
- **Output-token budgeting / generation overflow (r17 #2) is dropped without proving Ollama covers it.** v2 replaces v1's heuristic with Ollama's `truncate: false`, which stops *prompt* truncation—good—but drops output reservation (`max_tokens`) completely and leaves Ollama's `shift` on. Probe 5 never tested whether `truncate: false` rejects a prompt where `prompt_tokens <= num_ctx` but `prompt_tokens + max_tokens > num_ctx`.
- **Wire-level LiteLLM serialization check (r17 #4) is weakened.** C2's automated tests only mock `litellm.completion` and inspect the kwargs passed to it. That will not catch LiteLLM dropping `extra_body` or mis-merging `extra_body` + `num_ctx` across a LiteLLM version change; the single manual live check only exercises one route, not both `ollama/` and `ollama_chat/`.
- **`reasoning` field alongside `reasoning_content` (r15 #3):** v2 only checks `reasoning_content`. Some LiteLLM versions/providers populate `msg.reasoning` instead.
- **`CachedBackend` empty-after-strip case:** v2 adds read-time stripping for old cache files (good), but leaves undefined what happens when an old cache entry contained *only* `<think>…</think>` and no `tool_calls`. Stripping it to `text=""` and returning a `Response` would silently violate the non-empty-reply contract.

### Added that nobody asked for

- **Nothing materially out of scope.** `ThinkingOnly(EmptyResponse)`, the explicit `extra_body.truncate` override escape hatch, and the 8 Task 11 preconditions all answer concrete gaps raised in r15/r17. v2 is actually leaner than v1.

---

## 2. Review of C1, C2, and the Task 11 Handoff

### C1 — Strip thinking and stop retrying thinking-only replies

**Is it right?** Mostly yes—much stronger than v1—with four concrete edges to lock down before coding:
1. **`is_transient` subclass trap:** In `llm.py`, `is_transient` checks `isinstance(exc, (TimeoutError, ConnectionError, EmptyResponse))`. Because `ThinkingOnly` subclasses `EmptyResponse`, `is_transient` **must** check `isinstance(exc, ThinkingOnly)` and return `False` *before* the `EmptyResponse` branch. State this explicitly in the plan.
2. **Pass-order / nested-tag ambiguity in `strip_thinking`:** Consider `Answer <think>a</think> extra </think>` or nested `Answer <think>outer <think>inner</think> still</think>`. If you strip paired `<think>…</think>` non-greedily *first* and then strip everything up to any remaining `</think>`, you destroy `Answer` before the outer `<think>`. Specify exact left-to-right / pass-order semantics (e.g., strip an orphan `</think>` only when it occurs *before* any `<think>` in the original text, or define exact single-pass behavior).
3. **`CachedBackend` thinking-only cache entry:** If stripping an entry loaded from an existing cache file leaves `not text.strip() and not tool_calls`, specify whether `_load` discards that stale entry (forcing a re-fetch) or `complete` raises `ThinkingOnly`. Returning `Response(text="", …)` is wrong.
4. **Check `reasoning` as well as `reasoning_content`**, and verify it is a non-empty (non-whitespace) string before raising `ThinkingOnly`.

**Is C1's "Could break" complete?** No. Missing:
- Old cache file containing a thinking-only entry becoming either an empty downstream string or a new cache miss/error.
- Untagged rambling / chain-of-thought without `<think>` tags still passes straight through untouched (not fixed by C1).
- Real text preceding a nested `<think>` or stray trailing `</think>` being eaten if pass order is naive.

**Would each C1 "Fail on b32a57e" test really fail there?** (Verified against pasted `src/evoharness/llm.py` and `executor.py`.)
- One block stripped + leading newline trimmed: **Yes, fails.**
- Two blocks with real text between them: **Yes, fails.**
- Upper-case tags: **Yes, fails.**
- Unclosed tag → `ThinkingOnly`: **Yes, fails.**
- Orphan `</think>`: **Yes, fails.**
- Empty `content` with `reasoning_content` → `ThinkingOnly` after 1 call: **Yes, fails** (`b32a57e` raises `EmptyResponse` after `retries + 1` calls).
- **Thinking plus a tool call returns the tool call: WATCH OUT.** On `b32a57e`, `APIBackend._once` already returns the tool call without raising (with `resp.text == "<think>…"`). This test **only** fails on `b32a57e` if it explicitly asserts `resp.text == ""` in addition to keeping `tool_calls`.
- Two-node graph strips first reply's inline thinking from second prompt: **Yes, fails.**
- Cache file with tagged entry returns clean text: **Yes, fails.**
- Regression tests (tag-free odd whitespace byte-identical; plain empty retried `retries` times): **Correctly classified as regression** (pass on `b32a57e`).

---

### C2 — Ollama `truncate: false`, `--num-ctx`, and `ContextExceeded`

**Is it right?** Directionally right—server-side refusal on by default is far better than v1's `chars / 3`—with four concrete bugs/gaps to fix in the spec:
1. **Shallow-copy mutation bug in `APIBackend._params`:** `llm.py` does `params = dict(self.extra_params)`. If `self.extra_params` contains `{"extra_body": {"keep_alive": "5m"}}` and `_params` mutates `params["extra_body"]` in place (`setdefault("truncate", False)`), it permanently pollutes `self.extra_params["extra_body"]`—leaking `"truncate": False` into subsequent `openai/` calls on the same `APIBackend` instance! Always build a fresh copy: `eb = dict(existing)` (and validate `extra_body` is a `dict` or `None`).
2. **Generation-time context shifting (`shift`) + Precondition 4 gap:** If a prompt is just under `num_ctx` (e.g., 3,900 tokens in a 4,096 context), `truncate: false` may accept it (unprobed—see §3), leaving ~196 tokens before Ollama's `shift` silently evicts the front of the prompt mid-generation. Worse, v2 says Precondition 4 (`done_reason`/`finish_reason`) catches this—**it does not**, because with `shift: true` Ollama shifts the KV cache and can still finish with `done_reason="stop"`. To detect generation overflow, Precondition 4 also needs `prompt_tokens + completion_tokens >= num_ctx` (or probe `shift: false`).
3. **`ContextExceeded` parsing resilience:** If Ollama returns status 400 with `exceed_context_size` in a slightly different sentence format so the two token counts cannot be regex-parsed, fall back to a clean generic message rather than crashing on `None.group()` or echoing raw provider text (which would violate v2's Task 19 non-leakage promise).
4. **Python `bool` validation + cache docstring:** Validate `not isinstance(num_ctx, bool) and isinstance(num_ctx, int) and num_ctx > 0` in `APIBackend.__init__`. Also update `CachedBackend`'s docstring to note `num_ctx` alongside `temperature` and `max_tokens`.

*(Note: `cli.py` and `bin/swarm` were not pasted, so CLI flag wiring and `bin/swarm` forwarding are **UNVERIFIED: could not run / source not pasted**.)*

**Is C2's "Could break" complete?** No. Missing:
- **Generation-time silent shifting** when `prompt_tokens <= num_ctx < prompt_tokens + completion_tokens`.
- **LiteLLM version sensitivity:** Plain `truncate=False` was already dropped by LiteLLM 1.110.2; a LiteLLM upgrade/downgrade (or a different venv like `uv run`, which v2 itself suspects in Row 2) could silently stop forwarding `extra_body.truncate`, reverting to silent truncation with zero error and passing all mocked tests.
- **Mixed-provider `extra_body` pollution** if `extra_params["extra_body"]` is mutated in place.
- **CLI `--cache` stale hits** when re-running the same prompt with a different `--num-ctx` (cached reply bypasses server enforcement).
- **Ollama error-text changes** (if a future Ollama version rewords `exceed_context_size`, callers still get exit 1 via the raw 400 error, just without `ContextExceeded`).

**Would each C2 "Fail on b32a57e" test really fail there?**
- `extra_body.truncate is False` for both Ollama routes: **Yes, fails.**
- **User `extra_body` keys preserved and explicit `truncate: True` wins: SPLIT THIS.** On `b32a57e`, `APIBackend._params` already copies `self.extra_params` verbatim, so `extra_params={"extra_body": {"k": 1, "truncate": True}}` **already passes on `b32a57e`!** Only `"user extra_body key preserved AND truncate: False injected when unset"` fails on `b32a57e`; `"explicit truncate: True wins"` is a regression test.
- `num_ctx` present when set, on both routes: **Yes, fails** (`TypeError` on `num_ctx`).
- Mocked 400 `exceed_context_size_error` → `ContextExceeded` after 1 call with counts: **Yes, fails.**
- **Mixed run where only the judge raises it (3 solver calls, error names agent 3, exit 1): WATCH OUT.** On `b32a57e`, `executor.py` already makes 3 solver calls and wraps node 3's exception in `AgentError(3, …)`, and `cli.py` exits 1 (per r17). This test **only** fails on `b32a57e` if it asserts `ContextExceeded` (or its specific formatted message), not just agent 3 + exit 1.
- `--num-ctx 8192` accepted and forwarded by `bin/swarm`: **Yes, fails** (`cli.py` rejects `--num-ctx`; `cli.py`/`bin/swarm` not pasted).
- `--num-ctx 0` and `-5` rejected **with the positive-integer message**: **Yes, fails** (`b32a57e` prints argparse's unrecognized-argument error).
- **`APIBackend(num_ctx=0)` raises: WATCH OUT.** On `b32a57e`, `APIBackend(num_ctx=0)` already raises `TypeError` (unknown kwarg). The test **must** assert `ValueError` (with the positive-integer message) or it will pass on `b32a57e` for the wrong reason.
- Regression: `openai/x` gets neither `extra_body.truncate` nor `num_ctx`: **Watch out**—only passes on `b32a57e` if called without `num_ctx=` in the constructor; if testing `APIBackend(num_ctx=8192)` against `openai/x`, that belongs under "fail on b32a57e", not regression. Also add a mixed-provider test (`ollama/x` then `openai/x` on the same backend with `extra_params={"extra_body": {"x": 1}}`) to guard against in-place dict mutation.
- Regression: unrelated 400 stays provider's error: **Passes on `b32a57e`.**

---

### Moving benchmark items to "Preconditions on Task 11"

Does this leave Task 20's *"decide benchmark feasibility"* undone? **Yes, strictly speaking.** Precondition 7 admits today's only timings are single calls, so feasibility is still undecided when Task 20 closes.

Separating the code fixes (Task 20) from the benchmark amendment (before Task 11) **is** engineering-wise reasonable—you want C1 + C2 landed before timing whole arms with Colibri stopped. **However**, writing 8 preconditions as prose inside Task 20's plan is not a real gate:
- WP1 in `docs/plans/2026-11-27-six-fixes.md` remains actively contradictory until amended.
- If Task 20 is narrowed to C1 + C2 (updating Taskmaster 20), create an explicit tracked prerequisite (e.g., a separate Taskmaster task for "Amend WP1 & run dev-split feasibility check", blocking Task 11, or encode all 8 preconditions into Task 11's own blocking checklist) so Task 11 cannot start on the stale WP1 spec.

---

## 3. Probe Table Overreach

All probe rows are **UNVERIFIED: could not run** from here. Taking the author's reported rows at face value, these conclusions go further than the rows support:

1. **Rows 4 & 5 → C2's "refuses an over-long prompt, always / no client-side estimate needed":**
   - Row 5 only tested a prompt (3,541 tokens) that exceeded `num_ctx` (1,024) *by itself*. It did **not** test a prompt that fits inside `num_ctx` but leaves less than `max_tokens` for output (e.g., 800 tokens with `num_ctx=1024, max_tokens=512`). Notice Row 4 reported **514** prompt tokens (leaving ~512 for output), whereas Row 5's error compares `3541` against **`1024`** (the full context, not `num_ctx - max_tokens`). So Row 5 does **not** prove Ollama refuses prompts that starve generation and trigger mid-reply context shifting.
   - Row 5 also did not test requests with `tools` schemas or multi-turn message arrays.
2. **Rows 6 & 7 → combined `extra_body={"truncate": False}` + `num_ctx=N` on both routes:**
   - Row 6 tested `extra_body={"truncate": False}` and Row 7 tested `num_ctx=N` separately. LiteLLM's Ollama adapters merge `extra_body` and `options` in non-obvious ways; the table does not confirm both flags work *together* on both `ollama/` and `ollama_chat/`, and C2's live check only covers one route.
3. **Row 1 → "With this LiteLLM, separate thinking is already dropped":**
   - Code inspection proves `APIBackend._once` ignores `reasoning_content`, so *if* thinking arrives there, it is dropped.
   - Three single-prompt calls (one per model, excluding `qwen3.5-abliterated:9b`) do **not** show that these models never leak `<think>`, orphan `</think>`, or untagged thinking into `content` on other prompts/temperatures. (To v2's credit, it drops v1's overblown "Cause 1 is not what the write-up said" claim and still builds C1.)
   - Calling it "With this LiteLLM" blurs Ollama's server-side thinking parser with LiteLLM's field mapping; whether `uv run` had a different LiteLLM or whether Ollama/model sampling produced untagged `content` remains unknown.
4. **Row 2 → "about 18 minutes to fail":**
   - Extrapolating 360 s × 3 assumes all three `temperature=0.7` attempts exhaust all 4,096 tokens at the same rate (and includes any initial model load time in the first 360 s). Fair as a rough worst-case, slightly loose as a flat claim.
5. **Row 8 (chars ÷ 3 = 2,166 vs 4,728 tokens):**
   - Well-supported (dense math/symbols can easily hit ~1.4 chars/token) and legitimately justifies dropping the v1 heuristic.

---

## 4. Unverified Items & Scoreboard Against r15's Five Required Changes

### Needs running / could not verify

- **UNVERIFIED: could not run** — All 8 rows of the 2026-11-29 probe table (Ollama 0.32.5 + LiteLLM 1.110.2 behavior for `reasoning_content`, `truncate: false`, `extra_body` forwarding, `num_ctx` forwarding on both `ollama/` and `ollama_chat/`, and Row 8 token count).
- **UNVERIFIED: could not run** — Whether Ollama 0.32.5's `truncate: false` checks `prompt_tokens > num_ctx` or `prompt_tokens + num_predict > num_ctx`, and whether `extra_body={"truncate": False}` + `num_ctx=N` work together on both `ollama/` and `ollama_chat/` through LiteLLM 1.110.2.
- **UNVERIFIED: could not run** — `cli.py` and `bin/swarm` (files not pasted), plus the planned live check against the rig, `pytest`, and `ruff`.
- **UNVERIFIED: could not run** — GPU residency (`ollama ps` 100% GPU) and whole-arm timing on the 8 GB card with Colibri stopped.

### Scoreboard vs. r15's five required changes

| r15 # | Requirement | Met by v2? | Notes |
|---|---|---|---|
| **1** | Replace `chars / 3` with `litellm.token_counter` (or fixed counting) + effective `max_tokens` | **Mostly met (better prompt check; output budget dropped)** | Server-side `truncate: false` beats `token_counter` for prompt length, tools, templates, and Unicode. Gap: drops output-token reservation without proving `truncate: false` covers `prompt + max_tokens > num_ctx`. |
| **2** | Do not default Ollama to silent truncation; scope to Ollama; validate `num_ctx > 0` in `__init__`; define `extra_params["num_ctx"]` precedence | **Met** | `truncate: false` on by default for `ollama/` and `ollama_chat/` is cleaner than hardcoding `num_ctx=4096` (zero VRAM, respects custom Modelfiles). Fix shallow-copy `extra_body` bug and `bool` validation in `__init__`. |
| **3** | Fix C1: check `reasoning_content`/`reasoning`, non-transient thinking exhaustion, conditional whitespace, orphan `</think>`, run 4,096-token probe | **Mostly met** | All core fixes are in and overclaimed causality is gone. Gaps: check `reasoning` too, specify `CachedBackend` empty-after-strip behavior, specify orphan/nested tag pass order, note `ThinkingOnly` before `EmptyResponse` in `is_transient`. |
| **4** | Fix test matrix: split fail-on-`b32a57e` vs regression, assert positive-int message, add missing tests | **Partially met** | Split is much better and `--num-ctx 0/-5` message check is fixed, but 4 listed tests still have false-pass or misclassified-regression traps (`truncate: True` override, `APIBackend(num_ctx=0)`, thinking+tool_call, judge overflow), and no wire-level LiteLLM check exists. |
| **5** | Reconcile C3 with WP1/Cause 4 before Task 11 (roster, VRAM/context fit, error scoring, raw outputs, uncached latency) | **Partially met (deferred)** | All substantive requirements (plus Codex's node-cache & retry-accounting catches) are captured in Preconditions 1–8 and Taskmaster `11 -> 20`, but leaving WP1 contradictory and the amendment/feasibility check as untracked prose leaves a weak gate. |

---

VERDICT: GO WITH CHANGES

1. **Probe (or explicitly bound) the `prompt_tokens + max_tokens > num_ctx` case** on Ollama 0.32.5 with `extra_body={"truncate": False}` and `num_ctx=N` sent *together* on both `ollama/` and `ollama_chat/`. Update Precondition 4 so generation-time `shift` is detected via `prompt_tokens + completion_tokens >= num_ctx` (not `done_reason`/`finish_reason` alone), and add generation-time shifting and LiteLLM version drift to C2's "Could break".
2. **Tighten C1's edge-case contract:** (a) specify what `CachedBackend` does when stripping an old cache file entry leaves empty text and no `tool_calls` (discard stale entry or raise `ThinkingOnly`—never return `text=""`), (b) define exact pass order so an orphan `</think>` rule cannot delete real text before a paired/nested `<think>` block, (c) check `reasoning` alongside `reasoning_content` (non-whitespace string), and (d) explicitly require `is_transient` to check `ThinkingOnly` before `EmptyResponse`.
3. **Fix C2's implementation traps:** copy `params["extra_body"]` instead of mutating `self.extra_params["extra_body"]` in place (add a mixed-provider test on one `APIBackend` instance), reject `bool` in `APIBackend(num_ctx=...)`, and ensure `ContextExceeded` falls back cleanly without repeating raw provider text if the two token counts cannot be parsed.
4. **Fix the test matrix before building:** move `"explicit truncate: True wins"` (and `APIBackend()` on `openai/x`) to Regression; require `APIBackend(num_ctx=0)` to assert `ValueError` (not `TypeError`), `"thinking plus a tool call"` to assert `resp.text == ""`, and the judge-overflow mixed test to assert `ContextExceeded` / its message; exercise both `ollama/` and `ollama_chat/` with `num_ctx` + `extra_body` in the live check (or add a LiteLLM payload-transform test).
5. **Make the Task 20 → Task 11 feasibility handoff a real gate:** when updating Taskmaster 20 to drop feasibility from Task 20, create an explicit tracked Taskmaster task (or blocking checklist on Task 11) for the reviewed WP1 amendment + whole-arm dev feasibility check so Task 11 cannot start against the stale WP1 spec.
