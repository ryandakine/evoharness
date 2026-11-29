## 1. Drift & the "Cause 1" Claim

### What the plan drops, rewords, or adds vs. Task 20 and the WP2 write-up

- **Drops Cause 4 entirely.** The WP2 write-up explicitly listed Cause 4 ("Small or abliterated models make poor solvers and judges. The benchmark's mixed arm needs models that can at least stay on the question"). WP1 still specifies `qwen3:8b` (a thinking model) as the base model and puts `qwen3.5-abliterated:9b` (failed outright with empty text) as a solver and `deepseek-r1-abliterated:8b` (produced 15,098 chars of an invented bus-and-train problem) as the **judge** in Arm E. C3 quotes Ryan's 2026-11-29 approval ("one small non-thinking local model for most arms") without naming the model, updating WP1's base model, or fixing Arm E.
- **Rewords "set and enforce Ollama context size" into an opt-in flag.** Task 20 says *"pass a context size to Ollama and fail loudly when a prompt exceeds it."* The plan makes `--num-ctx` default to **unset**, which leaves Ollama silently truncating prompts by default on every normal `evoharness` run.
- **Defers "decide benchmark feasibility" instead of deciding it.** Task 20 asks to decide feasibility given the 19-minute/question run. C3 cites a single ~3 s/call measurement on `llama3.2` (3B, non-thinking) and punts timing the actual base model to the 50 dev questions in Task 11, while saying nothing about whether Arm E's 8B/9B models stay 100% on GPU at the chosen `num_ctx` when Colibri is stopped.
- **Narrows "strip thinking" to `<think>` in `content` only.** The write-up said *"Strip `<think>…</think>` (and the reasoning field) before passing it on."* The plan handles `<think>` tags in `APIBackend._once`, which applies to all replies (good for `extract_answer`, not just downstream passing), but ignores `reasoning_content` even for diagnostics when `content` comes back empty.
- **Adds** a new non-transient `ContextExceeded(ValueError)` exception, `bin/swarm` flag forwarding, and a custom `EmptyResponse` message for thinking exhaustion.

### Is "Cause 1 is not what the write-up said" justified?

**Half right, half over-reading.**

- **What IS justified from code inspection:** `APIBackend._once` only reads `msg.content`, so any thinking Ollama placed in `reasoning_content` was already dropped. Therefore, the 15,098 characters passed to the judge in the real run *must* have arrived in `msg.content`.
- **Where the plan over-reads Probe 1:** Probe 1 only tested **one** model (`deepseek-r1-abliterated:8b`) at **`max_tokens=400`**, whereas the real run used **`--max-tokens 4096`** across **four** models (`qwen3:8b`, `llama3.2`, `deepseek-r1-abliterated:8b`, `qwen3.5-abliterated:4B`, plus `qwen3.5-abliterated:9b` on attempt 1).
  - At `max_tokens=400`, `deepseek-r1-abliterated:8b` never finished thinking, so Ollama kept streaming into `reasoning_content` and never emitted `content`. That tells you nothing about what lands in `content` at `max_tokens=4096`, or how `qwen3:8b` / `qwen3.5-abliterated:4B/9b` behave.
  - Worse, Ollama's thinking parser only splits into `reasoning_content` when the model emits a clean opening `<think>`. Abliterated or role-prompted models frequently omit the opening `<think>` (emitting `...thinking...</think>\nAnswer` with an **orphan `</think>`**) or emit untagged chain-of-thought straight into `content`. Probe 1 never tested that.
  - Bottom line: the plan is right to flag that raw replies weren't saved and that tag stripping isn't proven to fix that exact 15k-char rambling. Calling Cause 1 "not what the write-up said" off one truncated 400-token probe overstates the evidence—and risks missing orphan `</think>` and empty-`content`/non-empty-`reasoning_content` exhaustion.

---

## 2. Change-by-Change Review

### C1 — Strip inline `<think>` in `APIBackend._once`

**Is it the right fix?** Partially, with four concrete gaps:
1. **Ignores `reasoning_content` on empty `content`.** Probe 1's *actual* failure mode—and the WP2 first attempt (`qwen3.5-abliterated:9b` at `--max-tokens 1500`)—produced `content == ""` with thinking in `msg.reasoning_content`. C1 only triggers the "spent its output on thinking" error when stripping `<think>` empties `content`. Inspect `getattr(msg, "reasoning_content", None)` (and `reasoning`) too so the diagnostic fires in the real Ollama case.
2. **Retrying thinking exhaustion 3× (`retries + 1`) is the wrong behavior.** `EmptyResponse` is in `is_transient`. When a model burns its entire `max_tokens` thinking (via `<think>` or `reasoning_content`), retrying the same `max_tokens` isn't a transient router hiccup—on an 8 GB GPU it burns 3× wall-clock minutes (and 3× money on paid APIs) to fail again. Raise a non-transient error (or carve thinking-exhaustion out of `is_transient`) instead of documenting the waste and shipping it.
3. **Orphan `</think>` is unhandled.** If a model template prefills `<think>` or an abliterated model drops the opening tag, `...thinking...</think>\nAnswer: 4` passes through C1 untouched. Decide explicitly whether to strip `^.*?</think>` when no `<think>` precedes it (or verify on the rig's models—`UNVERIFIED: could not run`).
4. **Whitespace contradiction in C1's own spec.** Stripping `<think>plan</think>` from `"<think>plan</think>\nAnswer: 4"` leaves `"\nAnswer: 4"`, not `"Answer: 4"`. If you unconditionally `.strip()`, a tag-free reply like `"  Answer: 4\n"` is no longer byte-identical. Only strip leading/surrounding whitespace when a tag was actually removed.

**Is "could break" complete?** No. Missing:
- Replies that legitimately include `<think>` in code/markdown/docs (e.g., reviewing `llm.py` itself); an unclosed `<think>` example in prose truncates the rest of the reply.
- ReAct tool loops (`run_react_node`): stripping modifies assistant messages stored in conversation history on subsequent turns (usually fine, occasionally breaks provider thought-signatures).
- Unconditional `.strip()` breaking tag-free whitespace preservation.
- `CachedBackend` keys don't encode stripping behavior, so pre-existing cache files silently return unstripped replies.
- 3× latency/cost amplification from retrying deterministic thinking exhaustion.

**Would each named test fail on `b32a57e`?**
- `"<think>plan</think>\nAnswer: 4"` → `"Answer: 4"`: **Yes, fails** (returns raw string).
- Multi-block and uppercase tags: **Yes, fails** (make sure the test puts real text *between* two `<think>` blocks to catch a greedy regex).
- Unclosed tag with nothing after raises `EmptyResponse` naming thinking: **Yes, fails** (returns raw string).
- **Reply with no tags is byte-identical: NO — already PASSES on `b32a57e`.** The Verification section's claim *"every new test fails on b32a57e"* is false for this test. Keep it as a regression guard, but don't claim it fails before the change.
- Two-node graph strips first node's thinking from second node's prompt: **Yes, fails**.
- **Missing tests:** (a) empty `content` + non-empty `reasoning_content` triggers thinking error without retries; (b) `<think>plan</think>` + `tool_calls` returns `text=""` and keeps `tool_calls` without raising.

---

### C2 — Send `num_ctx` to Ollama and refuse oversized prompts

**Is it the right fix?** Directionally yes (pre-flight fail-loud + passing `num_ctx`), but the implementation design has real bugs:
1. **Message/tool accounting bug:** Summing "total characters of all message contents" misses:
   - `params["tools"]` JSON schemas (500–3,000+ tokens in tool-using nodes).
   - `msg["tool_calls"]` function names and JSON arguments, where `msg["content"]` is often `None` (which will raise `TypeError` on `len(None)` if not guarded) or `""`.
   - List-shaped multimodal/structured `content` blocks (which `_once` already handles).
   - Chat-template framing tokens per message and Ollama Modelfile default `SYSTEM` prompts.
2. **`extra_params` interactions are unspecified:** `APIBackend._params` does `params.setdefault("max_tokens", self.max_tokens)`, so `extra_params["max_tokens"]` can override `self.max_tokens`. Pre-flight must read the effective `params.get("max_tokens")`, not `self.max_tokens`. Also define what happens if `extra_params` already contains `"num_ctx"` (reject in `__init__` or define precedence) and validate `num_ctx > 0` in `APIBackend.__init__` itself, not only in CLI arg parsing.
3. **Ambiguous behavior on non-Ollama providers:** C2 says `num_ctx` is only added to requests for `ollama/` and `ollama_chat/`, and "ignored" for other providers. Clarify whether the `ContextExceeded` pre-flight check is *also* skipped for non-Ollama models in a mixed-provider swarm.

#### Attack on the `ceil(chars / 3)` estimate

- **When it WRONGLY PASSES (silent truncation still happens):**
  - **Math, digits, equations, symbols (i.e., GSM8K itself!), JSON, code, logs, hashes:** Tokenizers split punctuation, operators, whitespace/indentation, and digit groups at **1.5–2.8 chars/token**. Relying on the probe prompt's "5.4 chars/token" (plain prose) gives false confidence.
  - **Non-Latin scripts / Unicode (CJK, Cyrillic, Arabic, emojis):** Python `len(str)` counts code points, not UTF-8 bytes; CJK often tokenizes at **0.5–1.5 chars/token**.
  - **Tool-using sessions:** Uncounted `tools` JSON schemas + `tool_calls` arguments + multi-turn role headers can add thousands of invisible tokens.
- **When it WRONGLY REFUSES (false positives):**
  - **Double penalty from `chars / 3` + full `max_tokens`:** Look at the WP2 real-run command (`--max-tokens 4096`). With `--num-ctx 4096`, `estimate + 4096 > 4096` rejects a **1-character prompt**. With `--num-ctx 8192` and `--max-tokens 4096`, any prompt over 12,288 chars (~2,500–3,000 real English tokens) is rejected even if actual output is 200 tokens.
  - **Normal English prose near the limit:** At ~4.5 chars/token, `chars / 3` overestimates by ~50%, throwing away ~33% of your VRAM context budget on an 8 GB card where you cannot casually double `num_ctx` without spilling to CPU.
- **Better mechanisms in LiteLLM / Ollama:**
  1. **`litellm.token_counter(model=..., messages=..., tools=...)` + safety margin (e.g., `1.15×` or `1.2×`):** LiteLLM is *already* an active dependency in `APIBackend`. Even when LiteLLM falls back to `tiktoken` (`cl100k_base`) for Ollama model names, BPE tokenization handles English, GSM8K math, JSON, code, CJK, message framing, and tool schemas far more accurately than `chars / 3` (typically within ±10–15% of Llama 3 / Qwen / DeepSeek tokenizers). Adding a ~15–20% buffer covers cross-tokenizer drift without wasting a third of VRAM or failing on digits/CJK. (`UNVERIFIED: could not run` `litellm.token_counter` in the repo's installed LiteLLM version to verify exact signature, `tools` support, and local speed.)
  2. **Post-call sanity check from Ollama's own behavior:** Look at Probe 3 in your own table: `num_ctx=1024` on a 3,544-token prompt returned **`514` prompt tokens** (because default `max_tokens=512`, leaving `1024 - 512 = 512` + framing!). That confirms Ollama reserves `max_tokens` out of `num_ctx` and silently clips the prompt to `~num_ctx - max_tokens`. You should still check pre-flight (to avoid wasting the call), AND if `litellm.token_counter` isn't exact, a post-call warning/error when `usage.prompt_tokens` is dramatically below the estimated count (or `prompt_tokens + completion_tokens >= num_ctx` with `finish_reason == "length"`) catches edge-case misses. (Whether Ollama 0.32.5 exposes a `/api/tokenize` endpoint or non-truncating option is `UNVERIFIED: could not run`.)

#### Should `--num-ctx` default to unset?

**No.** The plan conflates *raising* Ollama's context (which costs VRAM) with *enforcing* it (which costs zero VRAM).
- Leaving `--num-ctx` unset disables the pre-flight check completely, so default `evoharness` usage on Ollama **still silently corrupts answers**—directly violating Task 20 and the repo's fail-loud rule.
- **Better default:** For `ollama/` and `ollama_chat/` routes, default `num_ctx` to **`4096`** (Ollama's own default → **zero additional VRAM, zero new CPU spillover**), send `num_ctx=4096` (or enforce 4096), and fail loudly with `ContextExceeded` telling the user to pass `--num-ctx 8192` (or lower `--max-tokens`). Only caveat: it overrides custom Modelfiles with a higher baked-in `num_ctx`, which is easily solved by passing `--num-ctx` explicitly and vastly safer than silent front-truncation.

**Is "could break" complete for C2?** No. Missing:
- Commands with `--max-tokens >= --num-ctx` (like WP2's `--max-tokens 4096` with `--num-ctx 4096`) will fail on every prompt.
- Tool-using nodes with `content=None` crashing `len(content)`, or silently truncating due to uncounted `tools`/`tool_calls`.
- Mixed-provider runs (`ollama/` + `openai/`) if pre-flight isn't scoped cleanly to Ollama routes.
- `extra_params={"num_ctx": ...}` or `extra_params={"max_tokens": ...}` conflict/bypass.
- Users passing a large `--num-ctx` (e.g., 8192/16384) on an 8 GB GPU spilling layers to CPU and hitting the 19-minute slowdown.
- Non-benchmark CLI users with `--cache` hitting stale cached entries when changing `--num-ctx`.

**Would each named test for C2 fail on `b32a57e`?**
- `num_ctx` reaches request for both Ollama routes and not `openai/x`: **Yes, fails** (`TypeError` on unknown `num_ctx` kwarg).
- Prompt over limit raises `ContextExceeded` with 0 calls / 0 retries: **Yes, fails**.
- Prompt under limit passes: **Yes, fails** (until `num_ctx` kwarg exists).
- **`--num-ctx 0` and `-5` are argument errors: WATCH OUT.** On `b32a57e`, `argparse` exits 2 for *unrecognized* `--num-ctx`. If the test only checks `returncode != 0` or `SystemExit(2)`, it will **pass for the wrong reason** on `b32a57e`! Assert the error message rejects non-positive values specifically.
- Mixed run where only the judge prompt is too long fails naming agent 3: **Yes, fails**.
- `bin/swarm` forwards the flag: **Yes, fails** (assuming `bin/swarm` doesn't have it today; `UNVERIFIED: could not run` / `bin/swarm` source not pasted).

---

### C3 — Benchmark settings (recorded here, built in Task 11)

**Is it the right fix?** No—it leaves Task 11 / WP1 contradictory and unverified:
- **Contradicts WP1:** WP1 still sets base model = `ollama/qwen3:8b` (thinking model) and Arm E = `qwen3:8b`, `llama3.2`, `qwen3.5-abliterated:9b`, judge `deepseek-r1-abliterated:8b`. C3 doesn't name the chosen non-thinking base model, doesn't amend WP1, and doesn't fix Arm E.
- **No `num_ctx` / `max_tokens` budget math:** Doesn't pick a `--num-ctx` value or check whether a 3-solver judge prompt + `max_tokens` actually fits inside `num_ctx` while keeping every model 100% GPU on the 8 GB RTX 5060.
- **No "could break" or tests** (all deferred to Task 11).

---

## 3. What Is Missing Before the Benchmark Can Trust Its Numbers

1. **Lock a coherent model roster (fix Cause 4 + WP1 drift):** Name the exact non-thinking base model for Arms A–D, and replace or validate Arm E's abliterated/thinking models so you aren't benchmarking broken judge/solver models.
2. **Verify VRAM + context math end-to-end before running dev/test:**
   - With Colibri stopped, verify via `ollama ps` that **every** benchmark model loads **100% GPU** at the chosen `--num-ctx`.
   - Verify worst-case judge prompt size (`role + task + 3 × solver_max_tokens + judge_max_tokens <= num_ctx`) so Arms C, D, and E don't crash on long math solutions. If solver `max_tokens` is 1,024–2,048, `num_ctx=4096` *will* fail on multi-agent arms.
3. **Define error accounting (prevent survivorship bias):** Specify how `ContextExceeded`, `EmptyResponse`, or timeouts are scored in `benchmarks/run.py`. Dropping failed questions inflates accuracy on multi-agent arms (longer/harder questions fail first). Either fail the run and fix config, or score errors as `0` and report `error_count` per arm in `results.json` and `RESULTS.md`.
4. **Persist raw per-agent replies (do NOT defer past WP1):** Without saving per-node `outputs` (plus pre-strip/error diagnostics and `extract_answer` result), any score gap between arms is unauditable—exactly why WP2's 15k-char bug couldn't be diagnosed after the fact. `RunResult.outputs` already exists; persist it in the benchmark log.
5. **Fix wall-clock timing on cache hits:** WP1 pre-warms Arm E solvers model-by-model into cache and shares B3's samples with B5. Measuring wall-clock time of the cached pass will report ~0 s for cached calls and corrupt the accuracy–cost table. Record per-call latency on cache misses (in the cache record or benchmark log) and sum actual call latencies per question.
6. **Check `executor.py` `node_cache` key mismatch in Arm E pre-warming:** `run_genome` keys `node_cache` by `(i, model, sample, prompt)`. Running solver 1 or 2 as a 1-node graph sets `i=0`, whereas in the committee graph `i=1` or `2`—so `node_cache` will miss (only `CachedBackend` can hit, and only if `role`, `sample`, and `prompt` match byte-for-byte). Verify the pre-warm actually produces cache hits before an overnight run.
7. **Audit `extract_answer` on the 50 dev questions:** Unverified formatting mismatches (`1,200` vs `1200`, `$145`, `145.0`, judges restating solver numbers) can easily swing GSM8K scores by more than the ±5.5 pt confidence interval. (`extract_answer` source not pasted; `UNVERIFIED: could not run`.)
8. **Cache invalidation + GPU exclusivity check:** Start a fresh cache (include Task 20 commit / `num_ctx` / `max_tokens` / `temperature` / model digests in the cache hash) and record `ollama ps` (100% GPU check) at benchmark start so a restarted Colibri can't silently corrupt wall-clock timings.

---

## 4. Unverified Items

- **UNVERIFIED: could not run** — All 2026-11-29 probe table numbers (Ollama 0.32.5 `reasoning_content`, `num_ctx=1024` → 514 tokens, `num_ctx=8192` forwarding on both `ollama/` and `ollama_chat/`).
- **UNVERIFIED: could not run** — Whether `deepseek-r1-abliterated:8b`, `qwen3:8b`, or `qwen3.5-abliterated:4B/9b` emit inline `<think>`, orphan `</think>`, or untagged thinking in `content` at `max_tokens=4096`.
- **UNVERIFIED: could not run** — `litellm.token_counter` behavior, accuracy, `tools` support, and overhead in the repo's installed LiteLLM version, and whether Ollama 0.32.5 exposes a tokenize endpoint or `think: false` via LiteLLM.
- **UNVERIFIED: could not run** — 8 GB RTX 5060 VRAM fit (`ollama ps` 100% GPU) for all candidate benchmark models at `num_ctx=4096/8192` with Colibri stopped.
- **UNVERIFIED: could not run** — `cli.py`, `bin/swarm`, `extract_answer`, `pytest`, and `ruff` (code not pasted / tools disabled).

---

VERDICT: GO WITH CHANGES

1. **Replace `ceil(chars / 3)` with `litellm.token_counter(model=..., messages=..., tools=...)` plus a safety margin (e.g., 1.15–1.20×)** — or if keeping a fallback when `token_counter` fails, count serialized `tools`, `tool_calls`, list-shaped `content`, and UTF-8 bytes rather than `len(msg["content"])` (and guard `content=None`). Always use effective `params.get("max_tokens")`.
2. **Do not default `--num-ctx` to disabled/unset for Ollama.** Default Ollama routes (`ollama/`, `ollama_chat/`) to `num_ctx=4096` (zero extra VRAM) so silent prompt truncation is impossible by default, with an actionable error telling users to pass `--num-ctx` or lower `--max-tokens`. Explicitly specify that `num_ctx` and `ContextExceeded` apply only to Ollama routes (or state clearly if otherwise), validate `num_ctx > 0` in `APIBackend.__init__`, and define `extra_params["num_ctx"]` precedence.
3. **Fix C1's `reasoning_content`, retry, and whitespace bugs:**
   - Check `getattr(msg, "reasoning_content", None)` (and `reasoning`) when `content` is empty so Probe 1's actual failure mode gets the thinking-exhaustion error.
   - Make thinking-exhaustion non-transient (do not retry `retries + 1` times on deterministic `max_tokens` exhaustion).
   - Strip leading/surrounding whitespace *only* when `<think>` was actually removed so tag-free replies stay byte-identical.
   - Decide and document handling for orphan `</think>` (and run a `max_tokens=4096` probe on the rig's thinking models before claiming Cause 1 wasn't `<think>`).
4. **Fix the test plan and verification claim:** Remove the false claim that *"every new test fails on b32a57e"* (the no-tag byte-identical test already passes), assert specific non-positive validation text for `--num-ctx 0/-5` (so unrecognized-flag exit 2 doesn't give a false failure/pass), ensure the multi-block test puts text between blocks, and add tests for `reasoning_content`-only exhaustion, `<think>` + `tool_calls`, `content=None` + `tools`, `APIBackend(num_ctx<=0)`, and `extra_params["max_tokens"]`.
5. **Reconcile C3 with WP1 and Cause 4 before unlocking Task 11:** Name the exact non-thinking base model, fix or validate Arm E's model list, pick `--num-ctx` + `--max-tokens` so a 3-solver judge prompt fits and every model runs 100% GPU with Colibri stopped, and require Task 11 to (a) persist per-node outputs/errors, (b) score errors explicitly rather than dropping them, and (c) sum uncached call latencies rather than timing cache hits.
