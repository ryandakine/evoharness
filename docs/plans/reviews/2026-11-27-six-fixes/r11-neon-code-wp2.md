### 1. Plan items missing or different

- **High — `src/evoharness/cli.py:269-272`:** Plan: *"`cli.py` today demands a global `--model` before the preset loads (`cli.py:264-269`); `mixed` skips that requirement and takes prices per entry."* Text reporting checks `if args.price_in or args.price_out:`, so when per-entry prices come from `models.json` and CLI price flags are omitted, it prints `"Cost tracking disabled"` and hides `result.cost`. **Fix:** check `if any(m.price_in or m.price_out for m in models):`.
- **High — `tests/test_mixed.py:169-182`:** Plan: *"**Tests:** ... cost summed per model"*. The test only prices model 0 and asserts `cost > 0`, never verifying per-model summation. **Fix:** assign distinct prices to all 4 models and assert the exact summed cost.
- **Medium — `src/evoharness/cli.py:167-169`, `src/evoharness/mixed.py:92-97`:** Plan: *"Model list source, in order: `--models-file PATH`; else `$EVOHARNESS_MODELS_FILE`; else `~/.config/evoharness/models.json`... `--models a,b,c,judge` is a shortcut"*. `--models` silently overrides `--models-file` if both are passed. **Fix:** make `--models` and `--models-file` mutually exclusive in `argparse` (`cli.py` and `bin/swarm`).
- **Medium — Live verification missing:** Plan: *"**Verify:** `evoharness --preset mixed --models …` on four Ollama models on the rig, one real prompt."* No verification output or evidence included. **Fix:** run the four-model Ollama command on `rog` before committing.

### 2. Diff additions not in plan

- **Low — `scripts/install-agent-skills.sh:73`, `AGENTS.md:12`, `bin/swarm:112-113`:** Added `mixed` to the installer loop, `AGENTS.md` command list, and a `--mixed` flag in `bin/swarm`. **Fix:** keep if intended, otherwise trim to plan scope.
- **Low — `src/evoharness/mixed.py:22-23,56`:** Accepts bare strings inside `models.json` and defines model identity as `(name, api_base)` rather than `name`, introducing validation bypasses below. **Fix:** compare normalized model names or normalized effective endpoints.

### 3. Plan drift from owner's request

- **High — Solver count and distinctness (`src/evoharness/cli.py:78-90`, `src/evoharness/mixed.py:56-59`):** Fix 2 promised *"Kimi, Grok, Gemini and a local model as solvers, with a different model as judge"* (**4 distinct solvers + 1 judge = 5 models**). WP2 shrank this to 3 solvers + 1 judge and relaxed validation to *"at least two distinct solver models"* (allowing duplicate solvers, also contradicting `README.md:80`). **Fix:** confirm with owner whether 3 solvers with duplicates allowed is wanted; if not, require 3–4 distinct solvers and align `README.md:80`.
- **Low — `README.md:91-96`:** Example config uses OpenAI/Anthropic/Ollama/OpenRouter rather than the Kimi/Grok/Gemini/local stack requested. **Fix:** update the example to reflect the requested providers.

### 4. Bugs, secrets, validation, resolution, Windows, compatibility

- **High — Secret leak (`src/evoharness/mixed.py:62-65`):** If a user mistakenly puts a raw API key in `api_key_env` (e.g. `sk-...`), `env.get(var)` is `None` and line 65 echoes the secret in stderr (`environment variable sk-... is not set`). **Fix:** validate `api_key_env` against `^[A-Za-z_][A-Za-z0-9_]*$` in `_entry()` and raise without interpolating the value.
- **High — Validation holes (`src/evoharness/mixed.py:56-61`):** `(name, api_base)` allows a single-model committee or judge=solver via trailing slash (`http://h/v1` vs `http://h/v1/`), casing (`OpenAI/m` vs `openai/m`), or omitting `api_base` on one entry while repeating `LLM_API_BASE`/`--api-base` on another. **Fix:** pass effective default `api_base` into `validate_mixed()`, normalize case and trailing `/`, or enforce distinct normalized `name` values.
- **Medium — `NaN`/`Infinity` prices (`src/evoharness/mixed.py:45`):** `value < 0` accepts JSON `NaN`/`Infinity`, corrupting `result.cost` and `--json`. **Fix:** require `math.isfinite(value) and value >= 0`.
- **Medium — Empty flags and `~` paths (`src/evoharness/cli.py:288`, `src/evoharness/mixed.py:94-97`, `bin/swarm:175-178`):** `--models-file ""` silently falls through to env/home; `--preset committee --models ""` is silently ignored; `Path(models_file)` and `Path(env["EVOHARNESS_MODELS_FILE"])` skip `.expanduser()`, breaking `~/...` in env vars. **Fix:** check `is not None` and call `.expanduser()`.
- **Medium — Windows symlink (`bin/swarm-mixed:1`):** Mode `120000` git symlink checks out as a 5-byte text file on Windows without `core.symlinks`. **Fix:** use a Python console entry point/shim or document POSIX-only.
- Existing presets and flags: no backward-compatibility breaks found.

### 5. Weak tests

- **High — `tests/test_mixed.py:169-182`:** Only prices model 0 and checks `cost > 0`; passes if models 1–3 are dropped, `price_in`/`price_out` swapped, or text output suppresses cost. **Fix:** price all 4 models with distinct token counts, assert exact cost, and verify text output.
- **Medium — `tests/test_mixed.py:162-167`:** Replies contain `"from a/one"` and the assertion only checks `"[a/one]" not in judge_prompt`; passes if the harness leaks model names in any other format. **Fix:** return model-free solver text and assert none of `FOUR` appear in `judge_prompt`.
- **Low — `tests/test_mixed.py:265-266`:** `.exists()` passes on an empty file or broken Windows text stub. **Fix:** assert `(ROOT / "bin" / "swarm-mixed").resolve() == (ROOT / "bin" / "swarm").resolve()`.

### 6. Test run

UNVERIFIED: could not run

VERDICT: COMMIT AFTER FIXES
