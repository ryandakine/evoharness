# Task 20 plan v2 — thinking text and the local models' context limit

**Date:** 2026-11-29 · **Status:** not built · **Taskmaster:** 20 (must finish before 11, the benchmark)
Supersedes `2026-11-29-task20-thinking-and-context.md` (v1), reviewed by Gemini Neon (r15: GO WITH
CHANGES) and Codex (r17: NO-GO). Both said v1's size estimate was not enforcement and that v1
over-read its probes. This version replaces the estimate with a refusal by the model server itself.

## What is known, and how

Measured 2026-11-29 on the rig (Ollama 0.32.5) through the repo's installed LiteLLM 1.110.2.
"Observed" = seen in a probe today. Nothing below explains the 2026-11-28 bad run with certainty:
that run's raw replies were not saved.

| # | Observed | Meaning |
|---|---|---|
| 1 | Three thinking models (`deepseek-r1-abliterated:8b`, `qwen3:8b`, `qwen3.5-abliterated:4B`), 4,096 output tokens, the bad run's own question and role: thinking arrived in the separate `reasoning_content` field every time; `content` had no `<think>` or `</think>` | With this LiteLLM, separate thinking is already dropped: `APIBackend._once` reads only `content` |
| 2 | `deepseek-r1-abliterated:8b` used all 4,096 tokens thinking (14,244 chars), `content` empty, 360 s | Today that is an `EmptyResponse`, retried twice: about 18 minutes to fail. Close in size to the bad run's "15,098 characters", but there it was passed on as a reply; why is **unknown** (a different LiteLLM under `uv run` is one possibility, unchecked) |
| 3 | `qwen3:8b` and `qwen3.5-abliterated:4B` answered 145 (correct) in 121 s and 17 s | — |
| 4 | 3,541-token prompt, `num_ctx=1024`, default request: HTTP 200, 514 prompt tokens reported, the model said the key fact was absent | Silent cut from the front, confirmed. Not proven to be why the judge went wrong on 11-28 |
| 5 | Same request with `"truncate": false` in the body, on `/api/chat` and `/api/generate`: **HTTP 400, `exceed_context_size_error`, "request (3541 tokens) exceeds the available context size (1024 tokens)"**. With `num_ctx=8192` it answers normally | Ollama can refuse instead of cutting |
| 6 | Through LiteLLM: `truncate=False` as a plain argument is dropped (still cut); `extra_body={"truncate": False}` reaches the server and raises `BadRequestError` (status 400) on both `ollama/` and `ollama_chat/` | The switch must go in `extra_body` |
| 7 | `num_ctx=N` as a plain argument works on both routes (`ollama ps` shows the size) | — |
| 9 | Prompt of ~806 tokens, `num_ctx=1024`, `max_tokens=600`, `truncate: false` and `num_ctx` sent together through LiteLLM, both routes: accepted; the reply ran to 1,245–1,289 total tokens, past the context, with finish reason "stop" | `truncate: false` checks the prompt alone. A reply that outgrows the context makes Ollama drop the oldest tokens mid-reply, silently |
| 10 | Same with `"shift": false` added: generation stops when prompt + reply = exactly 1,024. Finish reason is "length" on `ollama_chat/` but "stop" on `ollama/` | `shift: false` prevents the silent drop; the finish reason cannot be trusted to flag it, the token sum can |
| 8 | A character-count estimate (v1's chars ÷ 3) put a 4,728-token maths prompt at 2,166 | v1's check would have passed a prompt that gets cut. Dropped |

## Changes

**C1. Clean thinking out of a reply, and stop retrying a model that only thinks.** `llm.py`.
- A function `strip_thinking(text) -> (text, removed: bool)`, tags case-insensitive, three passes in
  this order on the original text: (1) if the first tag in the text is a `</think>` (no `<think>`
  anywhere before it), drop everything up to and including it; (2) drop each `<think>…</think>` pair,
  non-greedy, across lines; (3) drop an unclosed `<think>` through the end. A `</think>` left over
  after pass 2 (nested or stray) is left as literal text: text before a paired block is never eaten. If something was
  removed, leading whitespace of the result is trimmed; if nothing was removed the text is returned
  unchanged, byte for byte.
- `APIBackend._once` applies it to `content`. Tool calls and token usage are untouched; a reply
  that is only thinking plus tool calls is valid (`text == ""`, tool calls kept).
- New `ThinkingOnly(EmptyResponse)`, raised when there is no text and no tool call **and** there was
  evidence of thinking (stripping removed something, or `reasoning_content` or `reasoning` on the
  message is a non-blank string). Message:
  the model used its whole output on thinking; raise `--max-tokens` or use a non-thinking model.
  `is_transient` tests for `ThinkingOnly` first and returns False (it subclasses `EmptyResponse`,
  which is transient), so it is not retried. A plain empty reply keeps today's
  `EmptyResponse` and today's retries.
- `CachedBackend._load` applies `strip_thinking` to text read from an existing cache file, so an old
  cache cannot feed tagged text downstream. An entry left with no text and no tool calls is
  discarded on load (a miss, so the call is made again); empty text is never returned.
- Could break: a reply that legitimately contains the literal tags (a model reviewing this very
  code) loses that span, and an unclosed literal `<think>` loses the rest of the reply. A reply
  that is inline thinking only succeeds today and becomes an error. A thinking-only reply that
  might have succeeded on a retry (temperature above 0) now fails on the first attempt. In tool
  loops the cleaned text, not the raw text, goes into the conversation history. An old cache entry
  that was thinking only becomes a miss. Not fixed by this: thinking written as ordinary prose
  with no tags still passes through.
- Tests (`tests/test_llm_thinking.py`, mocked LiteLLM). Fail on b32a57e: one block stripped and the
  leading newline trimmed; two blocks with real text between them (keeps the middle); upper-case
  tags; unclosed tag → `ThinkingOnly`; orphan `</think>`; empty `content` with `reasoning_content`
  → `ThinkingOnly` after exactly one call (same for the `reasoning` field); thinking plus a tool call
  returns the tool call **and `text == ""`**; text before a nested block survives; a cache file whose
  entry is thinking only is a miss; a
  two-node graph whose first reply has inline thinking: the second prompt lacks it; a cache file
  with a tagged entry returns clean text. Regression (pass before and after): a tag-free reply with
  odd whitespace is byte-identical; a plain empty reply is still retried `retries` times.

**C2. Make Ollama refuse an over-long prompt, always; let the user set the size.** `llm.py`, `cli.py`, `bin/swarm`.
- For a model whose name starts with `ollama/` or `ollama_chat/`, every request carries
  `extra_body={"truncate": False, "shift": False}`, built as a fresh dict each call from any
  `extra_body` in `extra_params` (never by changing the stored one, which would leak the switches
  into other providers' calls); explicit `truncate`/`shift` values there win and are the documented
  way to get the old behaviour back. `extra_body` in `extra_params` must be a dict. This is on by
  default and costs no memory. Other providers' requests are unchanged.
- `APIBackend(num_ctx: int | None = None)`, CLI `--num-ctx N`, forwarded by `bin/swarm`. Must be a
  positive integer, not a boolean (`ValueError` from `APIBackend.__init__`; the parser has its own message).
  When set, Ollama-route requests carry `num_ctx=N`. Unset: Ollama's own size applies, and the
  refusal still happens. `num_ctx` in `extra_params` together with the argument is a `ValueError`.
- New `ContextExceeded(ValueError)`, raised in two cases on an Ollama route. (a) Prompt too long: a
  provider error with status 400 whose text contains `exceed_context_size`. The message gives the
  two token counts when they can be parsed and a fixed sentence when they cannot; it never repeats
  the provider's text. (b) Reply ran out of room: `num_ctx` is set and the reported prompt tokens
  plus completion tokens are at or above it (row 10: the reply was cut at the limit). Both say to
  raise `--num-ctx`, lower `--max-tokens` or shorten the input. Not transient, never retried. The
  executor's existing `AgentError` names the agent and model; the CLI exits 1.
- No client-side estimate. The guarantees are: an over-long prompt is refused by the server before
  generating; a reply never pushes the prompt out of the context; with `--num-ctx` set, a reply cut
  at the limit is an error. Not covered, stated: with `--num-ctx` unset the harness does not know
  the limit, so a reply cut at Ollama's default limit is returned as it is (never with the prompt
  dropped). The README tells Ollama users to set `--num-ctx`; the benchmark always does.
- Could break: any Ollama run whose prompt was being cut silently now fails with exit 1. That is the
  point, and it changes behaviour for every Ollama user with no flag. An Ollama server older than
  the `truncate` field ignores it (silent cut continues; minimum version unverified, README says
  tested on 0.32.5). A proxy in front of Ollama that rejects unknown body fields would fail every
  call. `--num-ctx` larger than the card can hold pushes the model onto the CPU. A different LiteLLM
  version could stop forwarding `extra_body` (a plain `truncate=` argument is already dropped by
  1.110.2), bringing the silent cut back with every mocked test still green: the live check below
  is the only guard, so it is rerun whenever LiteLLM changes and at the start of the benchmark. The
  CLI `--cache` key does not include `num_ctx`: a cached reply is returned without the server check.
  If Ollama rewords its error, case (a) falls back to the provider's own 400 (still exit 1).
- Tests (mocked LiteLLM; assert on the exact keyword arguments handed to `litellm.completion`).
  Fail on b32a57e: `extra_body` has `truncate False` and `shift False` for both Ollama routes; a
  user `extra_body` key is preserved alongside them; one backend calling `ollama/x` then `openai/y`
  with `extra_params={"extra_body": {"k": 1}}`: the second call's `extra_body` is exactly `{"k": 1}`
  and the stored dict is unchanged; `num_ctx` present when set, on both routes, and absent for
  `openai/x` on a backend built with `num_ctx=8192`; a mocked 400 `exceed_context_size_error`
  becomes `ContextExceeded` after one call with the counts in the message, and with unparseable
  text gives the fixed sentence without the provider's text; mocked usage of 806 + 218 with
  `num_ctx=1024` raises `ContextExceeded`, and 806 + 100 does not; a mixed run where only the
  judge's call overflows: three solver calls, **the cause is `ContextExceeded`**, names agent 3,
  exit 1; `--num-ctx 8192` accepted and forwarded by `bin/swarm`; `--num-ctx 0` and `-5` rejected
  **with the positive-integer message**; `APIBackend(num_ctx=0)` and `num_ctx=True` raise
  **`ValueError`** (today: `TypeError` for an unknown argument). Regression (pass before and after):
  an explicit `truncate: True` in the user's `extra_body` is kept; a backend without `num_ctx` sends
  none to `openai/x`; an unrelated 400 stays the provider's error.
- Live check through the tunnel to the rig, on **both** `ollama/` and `ollama_chat/`, recorded in
  the review folder: the row-5 prompt with `--num-ctx 1024` exits 1 with the context message; with
  `--num-ctx 8192` it answers PELICAN; the row-9 prompt with `--num-ctx 1024 --max-tokens 600`
  exits 1 (reply ran out of room).

## Preconditions this puts on Task 11 (the benchmark) — not built here

Both reviewers said v1's "benchmark settings" paragraph left the benchmark plan contradicting what
was learned. These need an amendment to the WP1 section of `docs/plans/2026-11-27-six-fixes.md`,
reviewed like any plan, before Task 11 starts:

1. Model roster. WP1 still names `qwen3:8b` (a thinking model) as base and puts the two models that
   failed on 11-28 in the mixed arm, one as judge. Owner decision 2026-11-29: free, on the rig,
   Colibri stopped, one small non-thinking model for most arms. Name the base model and the mixed
   arm's four, with digests, chosen on the 50 development questions only.
2. Fit. Pick `--num-ctx` and `--max-tokens` so the judge's worst case (task + three solver replies
   + its own output) fits, and confirm with `ollama ps` that every model sits fully on the GPU at that size.
3. Failures are scored, not dropped: a context refusal, thinking-only reply or timeout counts as a
   wrong answer and is reported per arm.
4. Each agent's reply, token counts, finish reason and any error is saved per question. (The finish
   reason alone does not show a cut reply: row 10.)
5. Time and calls: seconds are summed from real calls, never from cache hits; retries are counted
   (today a retried call's first attempt and its tokens are not counted).
6. The plan to pre-run the mixed arm's solvers one model at a time must be shown to produce cache
   hits (Codex's test: it does not with the executor's node cache, whose key includes the node number).
7. Whole-arm timing on the development questions decides feasibility; today's only numbers are
   single calls (3 s for `llama3.2`, 17–360 s for the thinking models).
8. The cache name includes `num_ctx` and this task's commit.

Tracked, not prose: Taskmaster task 22, "Amend the benchmark plan section and time whole arms on
the development questions", holds these eight items; task 11 depends on 20 and 22. Task 20's own
"decide benchmark feasibility" line moves to task 22, because whole-arm timing needs C1 and C2 in place.

## Not in this task

- Shortening a solver's reply before it reaches the judge.
- Provider error text carrying credentials (Taskmaster 19). `ContextExceeded` builds its own message
  from the two numbers and does not repeat the provider's text.

## Gates and verification (none met yet)

- Order: plan reviewed → Taskmaster 20 updated with this text → build → review of the fix.
- `.venv/bin/python -m pytest -q` and `.venv/bin/ruff check .` pass in a normal writable shell.
- The "fail on b32a57e" tests are shown failing there; regression tests are proven once by mutation.
- The live check above.
- Gemini Neon code review before the commit; Codex code review after.

## Review trail

- r15 Neon on v1: GO WITH CHANGES (5). r17 Codex on v1: NO-GO (6).
- v2 answers: estimate replaced by server refusal (r15 #1, r17 #2); on by default (r15 #2, r17 #2);
  reasoning-only, retry, whitespace, orphan tag, tool calls, cache (r15 #3, r17 #3); test matrix
  split and specific messages (r15 #4, r17 #4); causal claims restated as observed/unknown (r17 #1);
  benchmark items moved to preconditions on Task 11 (r15 #5, r17 #5, #6).
- r18 Neon on v2: GO WITH CHANGES (5). Applied 2026-11-29 in this file: rows 9–10 probed and
  `shift: false` plus the token-sum check added (#1); C1 pass order, `reasoning`, cache discard,
  `is_transient` order (#2); fresh `extra_body`, boolean check, safe fallback message (#3); test
  matrix corrected, live check on both routes (#4); Taskmaster 22 (#5).
- Codex re-review of this file: pending (Codex out of quota until 18:13 on 2026-11-29).
