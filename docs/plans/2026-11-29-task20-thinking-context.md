# Task 20 plan: strip thinking, set and enforce Ollama context, fast judge (2026-11-29)

Repo: laptop `~/evoharness`. Task says expect b32a57e; actual HEAD is **df6b988** (child of b32a57e, "Close the holes ... F1-F8"), branch plan/benchmark-mixed-committee. Plan written against df6b988. Plan only; nothing edited.

## Done criteria (Ryan, 2026-11-29)
1. Mixed team answers a sample GSM8K question correctly in under 2 min on the rig.
2. Thinking text never reaches a downstream prompt or answer extraction; raw text kept in logs/cache.
3. No silent prompt truncation: over-window prompt raises, never trims.

## Measurements (rig, 2026-11-29, nothing stopped; Whisper held 2.1 GB, Colibri not running)
Question: GSM8K train #0 (Janet's ducks, answer 18), `/api/chat`, stream off, temperature 0, num_ctx 4096, num_predict 1500. "wall" includes model load (cold) except where load=0.

| model | think | wall s | load s | eval tokens | result |
|---|---|---|---|---|---|
| qwen3:8b | off | 14.7 | 6.6 | 122 | 18, correct |
| qwen3:8b | on | 36.5 | 0.1 | 534 (1488 chars thinking) | 18 |
| llama3.2:latest | off | 5.5 | 4.2 | 180 | 18 |
| qwen3.5-abliterated:4B | off | 8.9 | 7.8 | 101 | 18 |
| qwen3.5-abliterated:9b | off | 29.3 | 15.0 | 143 | 18 |
| deepseek-r1-abliterated:8b | on (only mode) | 97.4 | 6.6 | 1500 (cap hit) | NO ANSWER: 5986 chars thinking, content empty |
| deepseek-r1:14b | on (only mode) | 64.4 | 9.6 | 311 | 18 |

Findings:
- Non-thinking models answer in 5-15 s warm-ish; thinking costs ~4x tokens (qwen3:8b 122 vs 534). r1-abliterated:8b alone blows the 2-min goal and can exhaust max_tokens with empty content (matches the WP2 `EmptyResponse`).
- `think:false` works on qwen3:8b, qwen3.5 (4B, 9b). deepseek-r1 family cannot disable thinking (Ollama lists capability `thinking`; r1 ignores off) so they must not be judge or solver in the mixed preset.
- Context cost (`ollama ps`, Whisper resident): qwen3:8b = 6.0 GB at 4096 (36% CPU), 6.6 GB at 8192 (41% CPU); llama3.2 at 8192 = 3.1 GB, 100% GPU. So qwen3:8b already splits to CPU with Whisper loaded; 8192 costs 0.6 GB more. Caveat: single reading each, a previous model may not have fully unloaded.
- Ollama 0.32.5 supports `"truncate": false`: an over-window prompt returns HTTP 400 `exceed_context_size_error` (verified: 3026-token prompt, num_ctx 2048). With truncate true (default) it silently kept ~1026 tokens. This is the fail-loud mechanism; no token-count heuristic needed.
- Colibri: `colibri-server.service` (systemd user, inactive now, disabled). Voice-to-text is NOT a systemd unit in practice: `voice-to-text.service` and `voice-typer.service` exist but are inactive/disabled. The live one is a Cinnamon autostart (`~/.config/autostart/voice-typer-tray.desktop`) running `voice_typer_tray.py` (pid 2582, parent cinnamon-session), which spawns `voice_typer_whisper.py` (the 2.1 GB GPU holder, pid 2713), plus sibling `scripts/stuck_key_watch.py` (pid 2551).

## Decision: judge and solvers
- Judge must differ from the solvers (`validate_mixed`), so qwen3:8b cannot be both. Chosen set, all think-off and all measured correct: solvers qwen3:8b, llama3.2:latest, qwen3.5-abliterated:4B; judge qwen3.5-abliterated:9b (29 s cold, 143 tokens). Estimate: solvers ~30 s sequential incl. cold loads + judge ~30 s = 60-70 s; VRAM holds one 8B at a time so model swaps dominate. Not run end to end yet: step 3 below. Alternative if the 9b judge is slow with Whisper loaded: judge qwen3:8b, solvers llama3.2, 4B, 9b.
- Drop deepseek-r1 entirely from the benchmark config.

## Changes (minimal, in order)

### C1. think control + thinking strip (llm.py)
What:
- `ModelSpec` gains `think: bool | None = None` and `num_ctx: int | None = None` (frozen dataclass, defaults keep old behavior). `mixed.py` `ALLOWED_FIELDS` += `think`, `num_ctx`; `_entry` validates bool / positive int; `--models` string form leaves both None, and cli applies defaults (below).
- `APIBackend._params`: for model names starting `ollama`/`ollama_chat`, add `num_ctx` and, if `think` is not None, `think` via litellm kwargs. Unverified: whether the installed litellm forwards `think` and `truncate` to Ollama. Spike first (C1-spike below); if not forwarded, route `ollama_chat/` through `extra_body`, or call `/api/chat` directly in a small `OllamaBackend` (about 40 lines, same `Response`).
- `Response` gains `raw_text: str = ""` (full reply incl. thinking) and `thinking: str = ""`. `text` becomes the stripped answer. New `strip_thinking(text) -> str`: remove `<think>...</think>` blocks (non-greedy, DOTALL, case-insensitive), then remove an unterminated `<think>` tail (drop from the open tag to end). If result is empty after strip: raise `EmptyResponse` (transient, retried; message says thinking consumed the output limit).
- `_once`: read `msg.reasoning_content` / Ollama `thinking` field (`getattr(msg, "reasoning_content", None)` and `msg.get("thinking")` on provider_specific_fields) into `thinking`; `raw_text` = content with tags intact; `text = strip_thinking(content)`.
- Cache: `_persist` / `_load` store `raw_text` and `thinking` (default "" on old lines, so old cache files still load). Cached `text` is the stripped one.
Could break: `Response(...)` positional callers (new fields are keyword-default at the end, safe); MockBackend untouched; `tool_calls` path (`run_react_node` sums `resp.text`, now stripped, fine). Old cache lines contain unstripped text: handle by re-applying `strip_thinking` on `_load` (idempotent) so stale entries cannot leak thinking.
Tests (tests/test_api.py + new tests/test_thinking.py):
- `strip_thinking`: closed block removed; two blocks; unterminated `<think>abc` -> ""; no tag unchanged; tag mid-answer keeps text before and after; case/whitespace variants.
- fake litellm result with `reasoning_content="xxx"`, content `"Answer: 18"` -> `Response.text=="Answer: 18"`, `.thinking=="xxx"`.
- fake result content `<think>blah` (unterminated) -> EmptyResponse, retried once then raised.
- fake result content `<think>a</think>Answer: 18` -> text `Answer: 18`, raw_text keeps tags; persisted line has both; reload gives same.
- old-format cache line with `<think>` in text loads stripped.
- executor: parent output containing thinking never appears in child prompt: use a fake backend returning `<think>SECRET</think>Answer: 3` on node 0, assert `"SECRET" not in` the prompt the judge backend received, and `extract_answer` of final result has no tag text.

### C2. num_ctx explicit, fail-loud truncation, cache keys (llm.py, cli.py, mixed.py)
What:
- Defaults: `--num-ctx` flag, default **8192** for every Ollama model; per-model override in models file. Why 8192: judge prompt = role + task + 3 solver answers, each capped by `--max-tokens` (benchmark 1024 non-thinking) = about 3.5-4 K tokens worst case, so 4096 has no headroom and 8192 does. Cost measured: +0.6 GB for qwen3:8b (6.0 -> 6.6 GB), 3.1 GB for llama3.2. Day mode with Whisper resident (2.1 GB of 8.15 GB): qwen3:8b already ~36-41% CPU either way, so 8192 is a modest extra slowdown not a cliff; 4B and llama3.2 stay 100% GPU. Overnight with Whisper stopped: 8B fits with room, could go 16384 via the models file. Do not exceed 8192 by default (KV memory grows linearly).
- Truncation: pass `truncate: false` to Ollama (same plumbing as `think`). Ollama then returns HTTP 400 `exceed_context_size_error`; map that to a new non-transient `PromptTooLong(ValueError)` (not in `_TRANSIENT`, so no retry), message: model, num_ctx, token count from the error, hint to raise `num_ctx` or lower `--max-tokens`. Belt and braces: after each call, if `input_tokens >= num_ctx - 1` raise `PromptTooLong` too (covers servers that ignore `truncate`). `AgentError` wrapping already surfaces model name in cli; add a cli hint branch like the EmptyResponse one.
- Cache keys: `CachedBackend.key` currently `model.name|api_base|sample|prompt` and the doc admits it ignores generation settings. Add `num_ctx`, `think` (and `truncate`) to the raw string. Also `executor` node_cache key is `(i, model, sample, prompt)` where `model` is the frozen ModelSpec, so the new fields join it automatically (verify via test). Existing persisted caches will all miss once (acceptable; say so in the changelog line). Do not add max_tokens/temperature now (out of scope; note it).
Could break: any test asserting an exact cache key hash (grep `CachedBackend.key` in tests); `load_spec` building ModelSpec from dicts (check it passes new fields through, else mixed `think`/`num_ctx` are silently dropped: add a test); non-Ollama models must not receive `num_ctx`/`think`/`truncate` (a provider may 400 on unknown params): gate on name prefix.
Tests:
- key differs when only num_ctx differs; when only think differs; same inputs same key.
- `_params` for `ollama_chat/x` includes num_ctx=8192, think False, truncate False; for `openai/x` includes none of them.
- fake litellm raising an exception carrying the Ollama 400 text -> `PromptTooLong`, not retried (call count 1).
- `input_tokens == num_ctx` -> `PromptTooLong`.
- Real (rig, marked skip unless `EVOHARNESS_OLLAMA`): the 3026-token prompt at num_ctx 2048 raises; at 8192 succeeds. I already reproduced the 400 with curl.
- mixed: models file with `{"name":..., "num_ctx":4096, "think":false}` round-trips; `num_ctx: 0`, `"think":"no"` rejected.

### C3. Mixed preset / benchmark config (cli.py, docs)
What: no code change to the graph. Ship `docs/benchmark/models.mixed.json` (checked in, no secrets) with the four models above, `think:false`, `num_ctx:8192`. Mixed-preset judge role text unchanged. `--max-tokens` 1024 documented for benchmark. Remove deepseek-r1 from README/WP2 examples (one-line note in wp2 doc that it is superseded).
Tests: `resolve_mixed_models(models_file=docs/benchmark/models.mixed.json)` returns 4, judge distinct (extends tests/test_mixed.py).

### C4. Benchmark run wrapper interface (spec only; build with WP1)
`scripts/bench-run.sh` (runs on the rig, where Ollama and these processes live; laptop reaches Ollama by tunnel) with `--mode day|overnight` (default day).
- day: touches nothing; just execs the harness.
- overnight: record then stop, in this order, only if running: (a) `systemctl --user is-active colibri-server` -> remember, `systemctl --user stop colibri-server`; (b) voice-to-text: it is a Cinnamon autostart, not a unit. Detect by `pgrep -f voice_typer_tray.py`; record whether tray, `voice_typer_whisper.py`, `stuck_key_watch.py` were running; stop with `pkill -f` on those three (tray first so it does not respawn the child). Also stop `voice-typer.service` / `voice-to-text.service` if active (they are inactive now; keep the check so a future switch to systemd still works).
- `trap restore EXIT INT TERM HUP` registered BEFORE any stop. `restore`: if voice was running at start, relaunch `setsid nohup /home/ryan/voice-to-text-system/.venv/bin/python /home/ryan/voice-to-text-system/voice_typer_tray.py` (and stuck_key_watch.py) with `DISPLAY`, `XAUTHORITY`, `DBUS_SESSION_BUS_ADDRESS` captured at start (from the tray process environ or the session); then verify `pgrep` and log result; if Colibri was active, `systemctl --user start colibri-server`. Restore runs even if the benchmark crashes or gets SIGINT; SIGKILL cannot be trapped, so also write `/tmp/bench-run.restore` marker at stop time and have `bench-run.sh --restore` (and the wrapper start) honor a stale marker.
- Prints at start and end what it stopped/restored; exit code = benchmark's.
Tests: dry-run mode `BENCH_DRY=1` that echoes commands instead of executing, with a stub `systemctl`/`pgrep` on PATH: assert stop order, assert restore called on (i) normal exit, (ii) child `exit 3`, (iii) `kill -INT`, assert day mode makes zero stop/start calls. Live check once, interactively, with Ryan present (it kills his dictation tool for the test): not run in this plan.

## Order and verification
1. Spike (no commit): confirm litellm version forwards `think`, `num_ctx`, `truncate` to Ollama `/api/chat` (read installed litellm source / one real call on rig); decide litellm vs direct `/api/chat`. 
2. C1, then C2 (tests first each), then C3. `pytest --tb=short -q` full suite green.
3. Real run on rig, day mode, mixed config, GSM8K sample question: expect correct answer, `time` < 120 s, `--json` report shows no `<think>` in any node output, cache file has `raw_text`. Then a forced-overflow run (`--num-ctx 512`) must exit non-zero with `PromptTooLong`.
4. Review gates per ~/CLAUDE.md: plan-eng-review (touches cache keys, a state boundary), outside voice on this plan, Taskmaster subtasks under task 20, `/review` after build. C4 reviewed with WP1.

## Not verified
- litellm forwards `think`/`truncate` (spike).
- End-to-end team time (<2 min) estimated from per-model numbers only.
- Memory figures are single `ollama ps` readings under whatever else was resident.
- Whether `voice_typer_tray.py` relaunches cleanly from a non-GUI shell (needs DISPLAY/DBUS); test with Ryan present.
- GSM8K accuracy of this team beyond one question.
