# Task 20 plan — thinking text and the local models' context limit

**Date:** 2026-11-29 · **Status:** draft, not reviewed, nothing built · **Taskmaster:** 20 (blocks 11, the benchmark)

## Why

The one real run of the mixed preset (`docs/plans/reviews/2026-11-27-six-fixes/wp2-real-run-2026-11-28.md`)
returned a wrong answer: one solver wrote 15,098 characters about an invented problem and the judge
then answered that invented problem. The write-up named two causes to fix before the benchmark:
(1) thinking text is passed to the next agent; (2) Ollama cuts a too-long prompt from the front
without saying so. Cause 2 was marked "inferred, not confirmed".

## What was measured on 2026-11-29 (rig Ollama 0.32.5, the repo's installed LiteLLM)

| Probe | Result |
|---|---|
| `deepseek-r1-abliterated:8b`, `max_tokens=400`, both routes (`ollama/`, `ollama_chat/`) | `content` empty, no `<think>` tag in it; the thinking arrived in the separate `reasoning_content` field (1,447 and 1,272 chars) |
| `llama3.2`, ~3,540-token prompt with the key fact in the first sentence, default context | 3,544 prompt tokens reported: fits the default (4,096) |
| same prompt, `num_ctx=1024` | **514 prompt tokens reported, no error**, and the model said there was no secret word. Silent cut, front lost. Cause 2 confirmed. |
| same prompt, `num_ctx=8192` | 3,544 prompt tokens; `ollama ps` shows `CONTEXT 8192`. `num_ctx` passes through LiteLLM on both routes |

What this changes:

- **Cause 1 is not what the write-up said.** `APIBackend._once` reads only `content`, so thinking that
  arrives in `reasoning_content` is already dropped. The 15,098 characters in the real run were in
  `content`. Whether they were inside `<think>` tags or untagged rambling is **not known**: that run's
  raw reply was not saved. Tag stripping is therefore a guard for servers that inline the tags, not
  a proven fix for that run.
- **Cause 2 is real**, and Ollama reports nothing when it happens. The reported prompt-token count
  is the count after the cut, so it cannot be used to detect one.

## Changes

**C1. Strip inline thinking from a reply.** `llm.py` `APIBackend._once`: after `content` is read,
remove every `<think>…</think>` block (case-insensitive, across lines) and an unclosed `<think>` that
runs to the end of the reply. If nothing is left and there are no tool calls, raise `EmptyResponse`
with a message that says the model spent its output on thinking (raise `--max-tokens` or pick a
non-thinking model).
- Could break: a reply that legitimately discusses the literal text `<think>` loses that span. The
  cache then stores stripped text; old cache files keep unstripped text until their path changes.
  `EmptyResponse` is retried as transient (`is_transient`), so a thinking model that always runs out
  costs `retries + 1` calls before failing; unchanged from today, stated here.
- Tests (mocked LiteLLM, `tests/test_llm_thinking.py`): a reply `"<think>plan</think>\nAnswer: 4"`
  yields `"Answer: 4"`; multi-block and upper-case tags; an unclosed tag with nothing after raises
  `EmptyResponse` naming thinking; a reply with no tags is byte-identical; in a two-node graph the
  second node's prompt does not contain the first node's thinking text.

**C2. Send a context size to Ollama and refuse a prompt that will not fit.**
- `APIBackend(num_ctx: int | None = None)`, CLI `--num-ctx N` (positive integer), forwarded by
  `bin/swarm`. Default unset.
- When set, and the model name starts with `ollama/` or `ollama_chat/`: `num_ctx` is added to the
  request. For any other provider the flag is ignored (their servers reject or ignore it).
- Before the request, estimate the prompt's size as `ceil(total characters of all message contents / 3)`.
  If `estimate + max_tokens > num_ctx` (with `max_tokens` treated as 0 when omitted), raise a new
  `ContextExceeded(ValueError)` and make no call. It is not transient, so it is not retried. The
  executor already wraps it in `AgentError` naming the agent and model; the CLI prints it and exits 1.
- Why an estimate: there is no count of the uncut prompt to compare against (see the table). Three
  characters per token is deliberately pessimistic for English (measured here: about 5.4 characters
  per token on the probe prompt), so the check refuses some prompts that would have fitted and
  should not pass one that will be cut. Stated limit: text that runs under 3 characters per token
  (long digit strings, some non-Latin scripts) can still be cut silently.
- When `--num-ctx` is unset, nothing changes: Ollama's own default applies and a long prompt is still
  cut silently. The README says so and tells Ollama users to set it. (Alternative for the reviewer:
  default it to 8192 for Ollama routes. Not proposed because a larger context takes more memory and
  on an 8 GB card can push a model partly onto the CPU, which is the slowdown the real run already hit.)
- Could break: none for runs without the flag. With the flag, tool-using nodes send growing message
  lists, so a long tool session can now stop with `ContextExceeded` where it used to carry on with a
  cut prompt.
- Tests (mocked LiteLLM): `num_ctx` reaches the request for both Ollama routes and not for
  `openai/x`; a prompt over the limit raises `ContextExceeded` with zero calls and zero retries; a
  prompt under it passes; `--num-ctx 0` and `-5` are argument errors; a mixed run where only the judge's
  prompt is too long fails naming agent 3; `bin/swarm` forwards the flag.

**C3. Benchmark settings that follow from this (recorded here, built in Task 11).** The benchmark
runner always passes `--num-ctx`, and its cache hash includes it. Owner decision 2026-11-29: the run
is free, on the rig, with the Colibri server stopped, on one small non-thinking model for most arms.
Speed seen today with the card mostly free: `llama3.2` at 100% GPU answered in about 3 seconds per
call, against 1,150 seconds for one four-call question in the real run. The per-question time for
the plan's base model is measured on the 50 development questions before any test run.

## Not in this task

- Capping how much of a solver's reply is passed to the judge. With C2 an oversized judge prompt
  fails loudly; whether to shorten instead of fail is a design question for the benchmark write-up.
- Saving each agent's raw reply so a bad run can be diagnosed. Worth doing; separate task.
- Provider error text carrying credentials (Taskmaster 19).

## Verification

- `.venv/bin/python -m pytest -q` and `.venv/bin/ruff check .` pass; every new test fails on b32a57e.
- One real run through the tunnel to the rig: the probe prompt above with `--num-ctx 1024` must exit
  non-zero with the context message and make no model call; with `--num-ctx 8192` it must answer.
- Reviews: plan review by two outside models before any code; Gemini Neon code review before the commit; a second code review after.

## Review trail

- Plan review: pending.
