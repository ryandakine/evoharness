# Task 20 plan v3 (v2 + round-2 amendments): thinking strip, context control, fail-loud overflow (2026-11-29)

Supersedes `2026-11-29-task20-thinking-context.md` (Codex NO-GO, 13 findings). Repo: laptop `~/evoharness`, branch plan/benchmark-mixed-committee, HEAD df6b988 (verified). Plan only; nothing edited. Ryan split the work: the service/dictation run wrapper is a separate Taskmaster task (section "Deferred").

## v3 amendments (Codex round 2, r12; these win over the v2 text below)
Ryan approved folding the five round-2 findings in and building with no further plan review (bounded review policy: two rounds used). v3 HEAD at build start: 380a01d (descendant of df6b988). Rig Ollama reached from the laptop at the rig LAN address.

### A1. Nesting-aware think stripper (r12 #1, replaces C1 stripping algorithm)
Regex stripping turned `<think>outer<think>inner</think>SECRET` into `SECRET`. New `strip_thinking` is a left-to-right tag scanner (tags `<think>` / `</think>`, case-insensitive, nothing else), fail closed:
- depth 0, `<think>`: remember the text kept so far, enter depth 1.
- depth 1, `</think>`: back to depth 0, text inside dropped.
- depth 1, another `<think>` (nesting) -> malformed: return the text kept before the OUTER opening tag; nothing after it is ever forwarded.
- end of input at depth 1 (unterminated) -> same: keep only text before the opening tag.
- depth 0, orphan `</think>` (opening tag lost to the chat template): discard everything so far, continue after it (so `x</think>Answer: 3` -> `Answer: 3`).
Tests: the table from C1 plus `<think>outer<think>inner</think>SECRET`, `a<think>b<think>c</think>d</think>SECRET`, `ok<think>x` -> `ok`; through the executor (judge prompt and every `RunResult.outputs` value contain no SECRET) AND the cache path (legacy persisted line, repriced hit, new persisted line). C5 asserts "no SECRET sentinel", not only "no `<think>`".

### A2. Frozen routing shared by request and fingerprint (r12 #2, replaces C3 api_base rule)
LiteLLM 1.110.2 resolves Ollama routing after our params: `litellm.api_base` global (overrides even an explicit api_base), then the call's api_base, then `OLLAMA_API_BASE`, then `http://localhost:11434`. `APIBackend.__init__` snapshots the `litellm.api_base` global and `OLLAMA_API_BASE` once. One function `_api_base(model)` (global, else model.api_base, else backend api_base, else for `ollama_chat/` the frozen env, else the localhost default) feeds BOTH `params["api_base"]` and the fingerprint, so the sent request and the cache identity cannot differ, and a later env change cannot move traffic mid-run. Residual: a litellm global changed after construction is not seen (documented in the docstring).
Tests: two backends built under different `OLLAMA_API_BASE` values have different fingerprints; the same backend does not change when the env changes afterwards, and the request still carries the frozen base; a `litellm.api_base` global wins and is reflected; model.api_base vs backend api_base differ.

### A3. Exhaustion order and limits (r12 #3, replaces C1 empty-response rule and C2 post-call check)
In `_once`, after usage is read and BEFORE empty-response classification:
1. Context exhausted: `num_ctx` set, `input+output >= num_ctx`, output below the effective output limit (or the limit is None), and either `finish_reason == "length"` or the reply is empty -> `PromptTooLong` (non-transient, one attempt). Covers the case input 39, output 473, num_ctx 512, limit 700, empty content + reasoning.
2. Else empty and no tool calls: if thinking was present (`<think>` in raw content or non-empty `reasoning_content`) and an effective output limit exists and `output >= limit` -> `ThinkingExhausted` (non-transient); else `EmptyResponse` (transient, as today).
Effective output limit = the first present of `max_tokens`, `max_completion_tokens`, `num_predict` in the request params (so `extra_params` overrides count); `max_tokens=None` with no override means no limit, and `ThinkingExhausted` cannot fire. Tests: the 39/473/512/700 case with one attempt; `max_tokens=None` empty reply stays `EmptyResponse`; override via `extra_params={"max_completion_tokens": 40}`; a reply that fills the output limit is not misread as context exhaustion.

### A4. Fingerprint never resolves credentials (r12 #4, replaces C3 "computed from _params")
Split `_params` into `_settings(model, tools, tool_choice)` (everything but messages and credentials; no environment lookup for keys) and `_params` (= settings + messages + credentials). `fingerprint(model)` hashes `_settings` only. Test: with `api_key_env` naming an unset variable, `CachedBackend.complete` on a cached key returns the hit without error; a miss still raises the missing-credential error at request time.

### A5. Replay the real overflow, assert request body (r12 #5, replaces C2 test wording and C5)
- The overflow fixture is the REAL response captured from Ollama 0.32.5 via litellm 1.110.2 (HTTP 500, `exceed_context_size_error`, n_prompt_tokens 1526, n_ctx 512), served by a hermetic stub HTTP server; assert `PromptTooLong` (carrying 1526/512) and exactly one `/api/chat` request. The plan text calling it "400" was wrong; the status is 500, which `is_transient` would retry, so the typed check runs first.
- C5 acceptance passes `--max-tokens 1024` explicitly and the proxy asserts, for every captured body: `options.num_predict == 1024`, `options.temperature == 0`, `options.num_ctx == 4096`, top-level `think:false`, `truncate:false`, `shift:false`.
- 4096 stays a STARTING num_ctx. C5 measures judge headroom: the judge request's `prompt_eval_count` (from the proxied response) is reported against num_ctx; the "far below 4096" claim in C4 is withdrawn until measured. If the judge prompt plus output nears 4096 the run fails loud (PromptTooLong); one documented adjustment is allowed.

## Review trail (additions)
- r11: Codex round 1 on plan v1 (`reviews/2026-11-27-six-fixes/r11-codex-task20-plan-nogo.md`): 13 findings, folded into v2. Wrapper findings #1-#4 deferred to Taskmaster task 23.
- r12: Codex round 2 on plan v2 (`reviews/2026-11-27-six-fixes/r12-codex-task20-plan-v2-nogo.md`): NO-GO, 5 findings (nesting leak, routing in fingerprint, exhaustion order, credential-resolving fingerprint, verification wording). All five folded into this v3 (A1-A5). Ryan approved build without a third plan review; code review follows the build.

---
v2 text follows; section A1-A5 above override it where they conflict.

## Done criteria (Ryan)
1. Mixed team answers a sample GSM8K question correctly in under 2 min on the rig.
2. Thinking text never reaches the next model.
3. No prompt silently cut off.
Everything below is chosen only to satisfy these. Not in scope: services, dictation, universal defaults, raw-text retention.

## Probe results (run 2026-11-29; these replace assumptions in v1)
Laptop venv litellm is **1.110.2** (not 1.106.3); rig-local is 1.82.0. Serialized HTTP captured with a stub server (no model call); both versions agree. Ollama 0.32.5 on the rig.
- P1. `think=False` as plain kwarg -> top-level `"think": false` (good). `num_ctx=N` plain kwarg -> `options.num_ctx` (good). `truncate=False` plain kwarg -> `options.truncate` (WRONG place, Codex #5 confirmed). `extra_body={"truncate": False}` -> top-level `"truncate": false` (correct; also works with `shift`). Combined request: `{"options":{"temperature":0,"num_predict":50,"num_ctx":512},"stream":false,"think":false,"truncate":false}`. litellm sometimes fires a first `POST /api/show` before `/api/chat`; tests must filter on `/api/chat`.
- P2. `ollama/` prefix goes to `/api/generate` with a mangled `### User:` prompt (no chat template). Only `ollama_chat/` is acceptable.
- P3. Real Ollama, `truncate:false`, num_ctx 512, 1526-token prompt -> litellm raises `APIConnectionError` with `status_code` **500**; the text contains `exceed_context_size_error`, `n_prompt_tokens`:1526, `n_ctx`:512. Existing `is_transient` treats that class and status as transient, so it would be RETRIED. Typed detection must run before `is_transient`. Without `truncate:false` the same call silently succeeded with `prompt_tokens` 258.
- P4. Ollama `shift` (api/types.go v0.32.5): "shifts the chat history when hitting the context length limit instead of erroring". Real test, llama3.2, num_ctx 512, 39-token prompt, num_predict 700: default and `shift:true` produced 600 tokens (past the 473 that fit) with done_reason `stop`, i.e. prompt start silently evicted mid-generation. `shift:false` stopped at 473 with done_reason `length`. So `truncate:false` alone does NOT satisfy criterion 3; `shift:false` is required too.
- P5. Thinking exhausted (qwen3:8b, think on, max_tokens 40): litellm `finish_reason` = `stop` (not `length`), `completion_tokens` = 40, `content` = "", thinking in `reasoning_content`. Detect exhaustion by `completion_tokens >= max_tokens` with empty stripped text, not by finish_reason.
- P6. `think=False` on qwen3:8b: content `391`, `reasoning_content` None.
- P7. GSM8K facts (fetched official files): test #0 is Janet's ducks (answer 18); **train #0 is Natalia's clips, answer 72**. Sample question for this task: train #0 (Natalia), so the 200 test questions stay unseen. v1's timing table used Janet (test #0): those numbers are model-speed evidence only and must not be quoted as train results.
- Correction to v1 table: deepseek-r1-abliterated:8b took 97.4 s, which is under 120. It is excluded because it returned no answer (content empty after 1500 tokens, thinking cannot be disabled), not because of time.

## Decisions on Codex findings
| # | Decision |
|---|---|
| 5 | `truncate` and `shift` via `extra_body`; test serialized HTTP (C2). |
| 6 | Drop the `input_tokens >= num_ctx` heuristic entirely. Server 400 -> `PromptTooLong`. Added: `shift:false` + `finish_reason=="length"` when `input+output >= num_ctx` -> `PromptTooLong` (P4). Scope of "never trims": prompt at request time and during generation, for Ollama `ollama_chat/` models only. |
| 7 | Acceptance with no cache (CLI uses bare `APIBackend`, no `CachedBackend`, no `node_cache`; verified in cli.py) and a counting HTTP proxy proving 4 provider requests (C5). |
| 8 | No `--num-ctx` CLI flag (removes the precedence clash). Overflow test uses an explicit oversized fixture at effective num_ctx 512 and asserts the exception type (C5). |
| 9, 12 | Strip inside `Response.__post_init__`, the one place every Response is built: APIBackend, MockBackend, test fakes, cache load, repricing, ReAct aggregation. **Raw-text retention is DROPPED.** Why: nothing downstream needs it; `raw_text` was incomplete anyway (separate `reasoning_content`, litellm-transformed content, failed attempts never persisted, `complete_messages` never persists); keeping it adds fields to 4 reconstruct sites. Cost: thinking text is not available for debugging. Legacy cache lines stay untouched on disk (append-only file never rewritten) and are stripped on load. |
| 10 | Cache key uses effective settings via `APIBackend.fingerprint(model)` (C3). |
| 11 | Empty-after-strip with tool calls stays valid; thinking-exhausted is a typed non-transient error, no blind retry (C1). |
| 13 | num_ctx only in the benchmark models file, per model, starting at the measured 4096; no universal default; no performance claim beyond measured rows. |

## Changes (in order; tests written first for each)

### C1. Strip thinking at the Response boundary (llm.py)
What:
- `strip_thinking(text)`: (1) remove closed `<think>...</think>` blocks, non-greedy, DOTALL, case-insensitive, repeat; (2) if `<think>` remains, drop from it to end (unterminated); (3) if an orphan `</think>` remains (opening tag lost), keep only text after the last one. Only `<think>` tags; `<thinking>` etc. deliberately not handled.
- `Response.__post_init__`: `object.__setattr__(self, "text", strip_thinking(self.text))`. Idempotent. No new fields.
- `_once`: build `Response` from content only; never read `reasoning_content` into output. If stripped text is empty and no tool_calls: if (raw content had `<think>` or `reasoning_content` non-empty) and `completion_tokens >= max_tokens` -> raise new non-transient `ThinkingExhausted(ValueError)` ("thinking used the whole output limit: raise max_tokens or set think:false"); else raise `EmptyResponse` as today. Empty text WITH tool_calls returns normally.
- cli.py: hint branch for `ThinkingExhausted` next to the EmptyResponse one.
Could break: tests asserting raw text with `<think>` in a Response (grep shows none today; confirm); a legitimate answer that quotes `<think>` (accepted loss, documented). `is_transient`: `ThinkingExhausted` is a ValueError, not in `_TRANSIENT`, so not retried; add a test.
Tests (tests/test_thinking.py):
- strip table: closed; two blocks; mixed case; multiline; unterminated `<think>abc` -> ""; orphan `</think>` `x</think>Answer: 3` -> "Answer: 3"; no tags unchanged; tag mid-answer keeps text before and after.
- `Response("<think>SECRET</think>Answer: 3",...).text == "Answer: 3"`.
- Executor: a plain fake backend (not APIBackend) returns `<think>SECRET</think>Answer: 3` for node 0; assert `"SECRET"` absent from the prompt the judge node received and from every `RunResult.outputs` value.
- ReAct: fake `complete_messages` returns thinking + tool call, then thinking + final; assert `SECRET` absent from the messages list sent on turn 2 and from the final Response; a tool-call-only reply with empty text is valid.
- Cache: `CachedBackend` with a legacy persisted line whose text contains `<think>` -> loaded value stripped; repriced hit stripped; reload of a new persisted line equal.
- APIBackend with fake litellm: content `<think>a</think>Answer: 18` -> `Answer: 18`; `reasoning_content="hmm"` not in text; content `<think>blah` with completion_tokens == max_tokens -> `ThinkingExhausted`, call count 1; same with completion_tokens < max_tokens -> `EmptyResponse` retried (call count 3).

### C2. Ollama parameters, request shape, typed overflow (llm.py, mixed.py, cli.py)
What:
- `ModelSpec` += `think: bool | None = None`, `num_ctx: int | None = None` (defaults preserve behavior).
- `APIBackend._params`: if `model.name.startswith("ollama_chat/")`: set `params["think"]` when not None, `params["num_ctx"]` when not None, and merge `extra_body={"truncate": False, "shift": False}` into any user extra_body. Other providers get none of these.
- Typed errors: new `PromptTooLong(ValueError)`. In `complete_messages` wrap `_once`: if `"exceed_context_size_error"` in `str(exc)`, raise `PromptTooLong(model, n_prompt_tokens, n_ctx, hint)` parsed from the message; check this BEFORE `is_transient` (P3). After a successful call: if `finish_reason == "length"` and `input_tokens + output_tokens >= model.num_ctx` (only when num_ctx set) -> `PromptTooLong` ("context window full during generation").
- `mixed.py`: ALLOWED_FIELDS += `think`, `num_ctx`; validate `think` is bool, `num_ctx` is int > 0 and not bool; setting either on a name that does not start with `ollama_chat/` -> ValueError (P2). `cli._model_from` must pass both fields through (today it silently drops unknown keys).
- cli.py: hint branch for `PromptTooLong` (raise that model's num_ctx in the models file).
Could break: `ModelSpec` positional callers (new fields are last, defaulted); the node_cache key `(i, model, sample, prompt)` now varies with think/num_ctx (correct); a litellm upgrade changing kwarg routing (test below catches it).
Tests (hermetic, stub HTTP server capturing bodies; assert on `/api/chat` only):
- Serialized body for `ollama_chat/qwen3:8b`, num_ctx 512, think False: `options.num_ctx == 512`, top-level `think is False`, top-level `truncate is False`, top-level `shift is False`, and `truncate`/`shift` NOT inside `options`. Same for think None (no `think` key). `openai/x` request contains none of the four.
- Stub returns the real 400 body from P3 -> `PromptTooLong` with 1526/512, call count 1 (not retried).
- Stub returns `done_reason:"length"`, prompt_eval_count 39, eval_count 473, num_ctx 512 -> `PromptTooLong`; same with num_ctx 4096 -> normal Response (ordinary max_tokens stop is not an error).
- mixed: file entry `{"name":"ollama_chat/x","num_ctx":4096,"think":false}` round-trips to ModelSpec fields; `num_ctx` 0, -1, true, "4096"; `think` "no"; `num_ctx` on `openai/x` or `ollama/x`: all rejected.
- Real (rig, skipped unless `EVOHARNESS_OLLAMA=<base>`): llama3.2 at num_ctx 512 with a 1500-word prompt raises `PromptTooLong`; count-to-400 prompt with num_predict 700 at num_ctx 512 raises `PromptTooLong` (shift case, P4); small prompt at num_ctx 4096 succeeds.

### C3. Cache key from effective settings (llm.py)
What:
- `APIBackend.fingerprint(model) -> str`: sha256 over a canonical JSON of the effective request minus messages and api_key: model name, effective api_base (model's or backend's), max_tokens, temperature, extra_params, and the C2 additions (num_ctx, think, truncate, shift). Computed from `_params` so it cannot drift from what is sent. Temperature and max_tokens are therefore namespaced automatically (no separate-path rule needed; remove the "use a different path" sentence from the CachedBackend docstring).
- `CachedBackend.key`: `f"{model.name}|{fp}|{sample}|{prompt}"` where `fp = inner.fingerprint(model)` if the inner backend has one, else `model.api_base` as today (MockBackend, custom backends). `complete_messages` is unchanged (it never caches).
- node_cache in executor is per-call, one backend, keyed by the frozen `ModelSpec`; verified in fitness.py (`cache = {}` created inside `attribute`), so it needs no change.
Could break: every persisted cache misses once (old keys are never matched; old lines stay on disk). Tests that hard-code a key hash: grep found none (tests/ `key(` hits are Genome/numeric_key only).
Tests: key differs when only api_base differs (backend-level and model-level), only num_ctx, only think, only max_tokens, only temperature, only extra_params; identical inputs -> identical key; key independent of api_key and of price; backend without `fingerprint` keeps old behavior.

### C4. Benchmark models file (docs only)
`docs/benchmark/models.mixed.json`: solvers `ollama_chat/qwen3:8b`, `ollama_chat/llama3.2:latest`, `ollama_chat/huihui_ai/qwen3.5-abliterated:4B`; judge `ollama_chat/huihui_ai/qwen3.5-abliterated:9b`; each `think:false`, `num_ctx:4096` (the setting actually measured; the judge prompt for a 1024-max_tokens GSM8K team is far below it; if a judge prompt ever exceeds it the run now fails loud and that one number is raised). deepseek-r1 models are excluded (cannot disable thinking; r1-abliterated:8b returned no answer). Test: `resolve_mixed_models(models_file=...)` returns 4, judge distinct, fields present.

### C5. Acceptance (rig, after C1-C4 green; no code)
Setup: temperature 0, `--parallel 1`, `--max-tokens 1024`, no cache path anywhere (verified: CLI constructs `APIBackend` directly). A throwaway counting reverse proxy (stdlib, in `tmp/`, not committed) sits between the CLI and the rig Ollama and logs every `POST /api/chat` body.
1. Question: GSM8K **train #0** (Natalia clips, answer 72). Run `evoharness --preset mixed --models-file docs/benchmark/models.mixed.json --prompt <q> --json --api-base <proxy> --temperature 0 --parallel 1` under `time`.
2. Pass iff: wall < 120 s; answer 72; proxy logged exactly 4 `/api/chat` requests, 4 distinct model names, every body has `options.num_ctx == 4096`, top-level `truncate:false`, `shift:false`, `think:false`; no `<think>` in any `outputs` value of the JSON report; judge request body contains no `<think>`.
3. Repeat once with models unloaded first (`ollama stop <model>` per model, not a service stop) for a cold timing; report both. If cold > 120 s, report it, do not tune silently.
4. Overflow: models file copy where one solver has `num_ctx: 512`, `--prompt` = explicit fixture of 1500 repeated words (1526 tokens on llama3.2, measured). Assert exit code 1 and that the AgentError cause is `PromptTooLong` (check via the Python API in the same test and the stderr hint in the CLI run).
5. `pytest --tb=short -q` full suite green on the laptop.

## Review gates (per ~/CLAUDE.md)
Findings -> this plan -> plan review (eng + one outside voice; this touches cache identity and a trust boundary) -> Taskmaster subtasks under task 20 -> build -> `/review`. Codex re-check of this v2 only for the cache-key and Response.__post_init__ parts.

## Deferred: run wrapper (new Taskmaster task, NOT part of Task 20)
Requirements carried from Codex review of v1:
1. (#1) Guaranteed restore via an independent mechanism: state recorded before anything is stopped; recovery that works even if the wrapper is SIGKILLed (e.g. a transient `systemd-run --user` timer/unit or watchdog process, not a marker checked on the next invocation); restore result verified; benchmark exit 0 must not hide a restore failure.
2. (#2) Idempotent signal handling: defined exit codes for INT/TERM/HUP, wait for and terminate the benchmark child, cleanup runs once (no double restore on TERM then EXIT), tests that fail on continuing benchmarks and duplicate launches.
3. (#3) Restore through the original owner (systemd unit via systemctl, Cinnamon autostart via its launcher), stop supervisors before children so nothing respawns, verify termination, verify readiness (Whisper loaded, dictation working, not just `pgrep`), and account for Ollama still holding GPU memory when Whisper restarts.
4. (#4) Colibri stopped in ALL benchmark modes (day and overnight), restored afterwards; dictation stopped only in overnight mode.
5. Mode/arg design, dry-run stubs, and a live check with Ryan present.
Known facts from v1 to reuse: colibri-server is a systemd user unit; dictation is a Cinnamon autostart (`voice_typer_tray.py` -> `voice_typer_whisper.py`, plus `scripts/stuck_key_watch.py`), with inactive `voice-typer.service` / `voice-to-text.service` units.

## Not verified
- End-to-end team timing under the new config (C5 is the proof).
- Whether litellm >1.110.2 keeps `extra_body` top-level placement (C2 serialization test is the guard).
- Probes P3/P4/P5 ran on rig-local litellm 1.82.0 against real Ollama; the laptop 1.110.2 was verified only for request serialization against a stub, not for the error mapping.
- `ollama_chat/` finish_reason `length` mapping under litellm 1.110.2 (test C2 uses the stub to confirm).
- Memory/GPU impact of num_ctx 4096 beyond v1's single `ollama ps` readings.

## Acceptance outcome (built 2026-11-29, Sonnet 5.5; rig Ollama 0.32.5 reached from the laptop over the LAN, counting proxy)
- Real Ollama replies 400 (not 500) for the overflow body; litellm 1.82.0 surfaced it as a retried 500. Both statuses are tested and give one attempt.
- Run 1, models file as planned (judge huihui qwen3.5-abliterated:9b), cold, default 60 s timeout: 398.8 s, WRONG. The 9b judge ran 50%/50% CPU/GPU (Whisper holds VRAM, not touched), exceeded 60 s, was retried twice (6 requests), and its content is visible reasoning that never reached an answer in 1024 tokens (`think:false` has no effect on this fine-tune). Judge prompt_eval_count 1044 of 4096.
- Adjustment (one, as allowed): judge = qwen3:8b, solvers llama3.2, qwen3.5-abliterated 4B and 9b, `--timeout 300`. Run 2 (cold): 127.0 s, answer 72 correct, exactly 4 `/api/chat` requests, all with num_predict 1024, temperature 0, num_ctx 4096, think false, truncate false, shift false, no `<think>` in any request. Run 3 (repeat): 126.9 s. Judge prompt_eval_count 1283 of 4096, eval 410 (total 1693, 41% of the window).
- Verdict: correctness, thinking isolation, fail-loud and request-shape criteria pass; the under-2-minute target is MISSED by about 7 s on this rig (9b solver 499 tokens and 4B 546 tokens dominate). Task 20 stays in-progress. Open choice for Ryan: accept ~127 s, lower `--max-tokens`, or drop the 9b solver once a fourth fast model is pulled.
- Overflow via CLI: solver at num_ctx 512 with a 1500-word prompt exits 1 with the PromptTooLong hint, no retry.
