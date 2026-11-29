## A. Plan Review (`docs/plans/2026-11-29-wp2-fix-plan.md`)

### 1. Drift from owner's request and r11/r12 findings

- **Dropped completely — bare strings in `models.json`:** Both r11 (§2 Low) and r12 (§1 Medium, §2 Low) flagged that `mixed.py:25-26` accepts bare strings inside `models.json`, contradicting the WP2 contract (`{name, ...} ×4`) and `README.md`. r12 explicitly asked to "document accepted forms." The fix plan never mentions it in Part A, "deliberately not acted on," or Part B.
- **Weakened — A2 (cost test):** r11 (§5 High) specifically required **distinct token counts** across the four models so the test catches misattributed or swapped model pricing. Plan A2 weakens this to "prices all four models differently," and the test uses identical `(10, 5)` token counts on every call. Any permutation of the four models' prices produces the exact same total.
- **Weakened — A3 (`--models` + `--models-file` mutual exclusion):** r11 (§1 Medium) asked for mutual exclusion in `argparse` in both `cli.py` and `bin/swarm`. Doing it only in `resolve_mixed_models` omits it from `--help` usage and leaves `bin/swarm mixed --models a,b,c,d --models-file ""` silently succeeding (until B1 lands).
- **Weakened — A4 / B2 (model identity):** r12 (§4 High, §5 Medium) asked to compare model identities independently of endpoint spelling and specifically called out `test_same_name_on_a_different_endpoint_is_a_different_model` as endorsing the bug. The code kept `(name, api_base)` and kept that test; B2 then understates the remaining hole as "a deliberate dodge" (`localhost` vs `127.0.0.1`), missing a common *accidental* bypass: omitting `api_base` on one entry (so LiteLLM uses the provider's built-in default URL) while writing `https://api.openai.com/v1` or `http://localhost:11434` on another when `LLM_API_BASE` is unset.
- **Weakened — A11 (live verification gate):** The plan marks the rig verification done while casually noting "(wrong answer, 1,150 s; causes → Taskmaster 20)" and pointing to `reviews/2026-11-27-six-fixes/wp2-real-run-2026-11-28.md` (missing the `docs/plans/` prefix). Because the write-up is dated 2026-11-28 and not pasted here, it is unclear whether it ran on `b32a57e` or pre-fix code, and whether the wrong answer was model quality vs. a harness bug (e.g. judge prompt/parsing).
- **Sloppy justification in "deliberately not acted on":** Calling `scripts/install-agent-skills.sh` and `AGENTS.md` "wrapper routing" is inaccurate; and keeping OpenAI/Anthropic/Ollama/OpenRouter in the README example because "his real config lives outside the repo" dodges r11's point (an example naming Kimi/Grok/Gemini/Ollama exposes no private config or secrets).
- **Unrequested additions omitted from plan accounting:** r12 (§2 Low) also noted unknown-field/type/price restrictions and rejecting mixed flags on other presets as unrequested additions to document; the plan only accounts for `--mixed`, installer/AGENTS, and the single-model fallback.

### 2. Part A row-by-row check (code, "Could break", revert test)

| # | In `b32a57e`? | "Could break" honest & complete? | Named test fails if fix reverted? |
|---|---|---|---|
| **A1** | Yes (`cli.py:269`). | **Incomplete.** Misses two cases: (1) partial pricing (e.g. the README's own example prices 1 of 4 models) now prints `Nominal inference cost: $...` as if it were the full run cost, silently treating unpriced models as $0; (2) passing CLI `--price-in`/`--price-out` with a spec whose per-model prices are all `0` now prints "Cost tracking disabled" instead of `$0.000000`. | **Yes.** `argv` omits CLI price flags, so reverting prints "Cost tracking disabled" and fails both text assertions. |
| **A2** | Partially (`test_mixed.py:209-227`). | Honest ("Test only"). | **Partially.** Catches dropping a model or swapping `price_in`/`price_out`, but does **not** catch permuting model-to-price attribution because every call uses `(10, 5)` tokens. |
| **A3** | Yes (`mixed.py:109-110`). | Mostly honest; also affects direct Python callers of `resolve_mixed_models` passing both args. Does not cover `bin/swarm` until B1. | **Yes.** Both tests assert `"not both"` and fail if `--models` silently wins. |
| **A4** | Yes (`mixed.py:57-60,75`, `cli.py:306`). | **Incomplete.** Omits: (1) configs relying on the old "2 distinct solvers" rule now exit 2; (2) `.lower()` on `api_base` lower-cases case-sensitive URL path segments, not just the host. | **Partially — big gap.** Reverting `< 3` or `_identity` normalization fails the unit tests, **but reverting `default_api_base=args.api_base` in `cli.py:306` (or its forwarding in `resolve_mixed_models`) fails ZERO tests**, because `default_api_base` is only unit-tested on `validate_mixed` directly. |
| **A5** | Yes (`mixed.py:17,44-47`). | Honest, but misses a security limit: any pasted secret matching `[A-Za-z_][A-Za-z0-9_]*` (e.g., Gemini `AIzaSy...` keys without hyphens, `ghp_...`, `sk_live_...`) still passes `_ENV_NAME` and is echoed verbatim on line 82. | **Yes.** Reverting `_ENV_NAME` causes `"sk-live-SECRET-123"` to hit line 82 and echo the secret. |
| **A6** | Yes (`mixed.py:32-33`). | Honest. | **Yes.** Echoing the bad key fails `assertNotIn("sk-SECRET-AS-A-FIELD", ...)`. |
| **A7** | Yes (`mixed.py:51`). | Honest. | **Partially.** Reverting `isfinite` fails on `nan`/`inf`, **but reverting `isinstance(value, bool)` fails ZERO tests** — `test_unknown_fields_bad_names_and_bad_prices_are_rejected` never passes a `bool` price. |
| **A8** | Partially (`cli.py:288`, `mixed.py:111-120`; `bin/swarm` missed → B1). | **Incomplete.** Scripts passing `--models-file ""` (relying on fallback to env/home) or a trailing comma in `--models` now exit 2 instead of working. | **Partially.** Reverting `args.models is not None`, blank-name rejection, `models_file=""`, or `.expanduser()` fails tests; **reverting `args.models_file is not None` in `cli.py:288` fails ZERO tests** (only `--models ""` is tested on `committee`). Also `models_file=""` is tested without a fallback env/home file present (only the error regex catches fallthrough). |
| **A9** | Yes (`test_mixed.py:173,200-206`). | Honest ("Test only"). | **Yes** (as a regression guard: solver text no longer contains model names, and all four names are checked). |
| **A10** | Yes (`test_mixed.py:322-326`). | Honest (explicitly points to B4 on Windows). | **Yes on POSIX** (a text stub fails `.resolve()`); **no on Windows** (still only `.exists()`). |
| **A11** | Not in pasted diff. | — | Cannot verify (write-up not included; reported wrong answer in 1,150 s). |
| **A12** | Yes (no code change, confirmed 2026-11-29). | — | — |

---

## B. Code Review of the Fix (`b32a57e`)

### (a) r11/r12 findings missing or done differently

1. **`bin/swarm:175-178` drops empty `--models` / `--models-file`** (r11 §4 Medium): Still uses `if args.models:` / `if args.models_file:`, silently falling back to env/home config, letting `bin/swarm mixed --models a,b,c,d --models-file ""` bypass "not both", and letting `bin/swarm committee --models ""` silently succeed. (Tracked in B1.)
2. **Mutual exclusion not in `argparse`** (r11 §1 Medium): Implemented only inside `resolve_mixed_models`, not in `cli.py` or `bin/swarm` parsers.
3. **Model identity still `(name, api_base)`** (r11 §2/§4 High, r12 §4 High & §5 Medium): `test_same_name_on_a_different_endpoint_is_a_different_model` (`test_mixed.py:65`) still endorses it. Still bypassable accidentally via provider default URLs (`"openai/gpt-4o"` vs `{"name": "openai/gpt-4o", "api_base": "https://api.openai.com/v1"}`, or `ollama/m` with/without `http://localhost:11434`) when `LLM_API_BASE` is unset, plus `localhost` vs `127.0.0.1` / hostname vs IP.
4. **Uniform token counts in cost test** (r11 §5 High): `reply()` returns `(10, 5)` for all 4 calls, so `test_a_models_file_supplies_endpoints_keys_and_prices` cannot detect misattributed per-model prices.
5. **Bare strings in `models.json` undocumented** (r11 §2 Low, r12 §1 Medium & §2 Low): `mixed.py:25-26` accepts strings; `README.md` only documents objects.
6. **Residual secret echo for identifier-shaped keys** (r11 §4 High, r12 §4 High): `mixed.py:44,82` still echoes any pasted token matching `[A-Za-z_][A-Za-z0-9_]*` (e.g. `AIzaSy...` Gemini keys without hyphens, `ghp_...`, `sk_live_...`).
7. **Inherited credential leak in `cli.py:363`** (r12 §4 High): Deferred to Taskmaster 19; `mixed` increases exposure because it loads per-model keys via `api_key_env`.
8. **Single-model fallback in `PRESETS["mixed"]`** (r12 §2 Low): Kept, and `test_mixed_is_listed_and_still_loads_as_a_plain_spec` still doesn't call `load_spec` (tracked in B3).
9. **Windows symlink `bin/swarm-mixed`** (r11 §4 Medium, r12 §4 Medium & §5): Kept as symlink; test skips `.resolve()` on Windows and never executes the launcher (tracked in B4).
10. **README example providers** (r11 §3 Low): Still OpenAI/Anthropic/Ollama/OpenRouter rather than Kimi/Grok/Gemini/local.

### (b) Work in the code that neither WP2 nor r11/r12 asked for

- `bin/swarm:112-113`: `--mixed` flag (WP2 asked for `bin/swarm mixed "…"`, `swarm-mixed`, and flag forwarding).
- `mixed.py:25-26`: Bare string entries inside `models.json` (WP2 specified `{name, api_base?, api_key_env?, price_in?, price_out?}`).
- `cli.py:75-90`: Keeping `PRESETS["mixed"]` valid as a single-model spec (unrequested; r12 asked to remove it).
- `cli.py:288`: Rejecting `--models`/`--models-file` on non-`mixed` presets (good guardrail, though not in WP2).
- `mixed.py:51`: `isinstance(value, bool)` check on prices (good guardrail, though unrequested and untested).
- Per r11/r12 (not pasted in this diff): `scripts/install-agent-skills.sh` and `AGENTS.md` additions.

### (c) Bugs and defects introduced by the fixes

1. **`default_api_base` not stripped in `cli.py` or `_identity` (`cli.py:284,306`, `mixed.py:59-60`):** `_entry()` strips `api_base`, but `cli.py` passes raw `args.api_base` / `LLM_API_BASE` and `_identity()` calls `base.rstrip("/").lower()` without `.strip()`. A padded `LLM_API_BASE=" http://h/v1 "` or whitespace-only `LLM_API_BASE="   "` defeats the duplicate check. (Eliminated entirely if B2 switches to name-alone.)
2. **Case-sensitive URL paths lower-cased in `_identity` (`mixed.py:60`):** `base.rstrip("/").lower()` folds path case (RFC 3986 paths are case-sensitive), not just scheme/host. (Also eliminated if B2 switches to name-alone.)
3. **Partial-pricing silent $0 in `_report` (`cli.py:269`):** If 1 of 4 models has prices and 3 do not (the exact pattern shown in `README.md:91-96`), `_report` prints `Nominal inference cost: $0.000xxx` with no indication that 3 models were unpriced.
4. **`expanduser()` ignores the `home` parameter (`mixed.py:118,120`):** `resolve_mixed_models(..., home=...)` honors `home` for the default config path (line 122), but `Path(...).expanduser()` on `models_file` and `EVOHARNESS_MODELS_FILE` reads process `HOME`/`USERPROFILE` instead (forcing `test_mixed.py:138` to patch `os.environ`). Minor API quirk.
5. **Unwrapped `UnicodeDecodeError` in `_from_file` (`mixed.py:86-97`):** `UnicodeDecodeError` is a `ValueError`, not an `OSError`, so a non-UTF-8 file bypasses `_from_file`'s clean error handling (minor; does not echo file contents).
6. **Three test-coverage holes in the new tests:** no CLI/resolver test for `default_api_base`, no `bool` price test despite A7 claiming it, and no `--preset committee --models-file ""` test.

---

## C. Part B Dispositions (B1–B4)

- **B1 (`bin/swarm` empty-flag forwarding): RIGHT.** Switching `if args.models:` / `if args.models_file:` to `is not None` closes the missed half of r11's empty-flag bug and stops `bin/swarm mixed --models a,b,c,d --models-file ""` from bypassing mutual exclusion. Add a test for `--models ""`, `--models-file ""`, and passing both together with one empty.
- **B2 (Model identity): PICK "identity by name alone" — NOT "document the limit."**
  - **Why:** The stated purpose of `mixed` is avoiding shared model blind spots (`mixed.py:3`, `README.md:79`). Running the same model weights on two endpoints (e.g. direct API + proxy/mirror, or two hosts) is still the same model with the same blind spots — the supposed "legitimate case" undermines the preset's entire point and only matters for misnamed local models that can easily be given distinct names.
  - Meanwhile, `(name, endpoint)` fails on *accidental*, realistic configs — not just deliberate dodges: omitting `api_base` on one entry (using LiteLLM's default URL) while spelling `https://api.openai.com/v1` or `http://localhost:11434` on another, or mixing `http://rog:11434` and `http://100.92.26.19:11434` (Tailscale hostname vs IP).
  - Identity by `model["name"].lower()` alone is simpler, matches the WP2 contract ("three distinct solver models; the judge is not one of the solvers"), satisfies r12, and lets you delete the untested `default_api_base` plumbing and its whitespace/path-casing bugs in one shot. Keep a one-line doc note that provider-prefix aliases for the same weights (e.g. `ollama/m` vs `ollama_chat/m`) are not resolved.
- **B3 (`test_mixed_is_listed_and_still_loads_as_a_plain_spec`): RIGHT.** Keeping `PRESETS["mixed"]` valid for programmatic `load_spec` callers (and actually calling `load_spec(PRESETS["mixed"], ModelSpec("m", 0, 0))` in the test to assert 4 nodes on 1 model) is clean and pins the comment in `cli.py:76-77` as well as verifying `load_spec` tolerates `"needs_models": 4`.
- **B4 (`bin/swarm-mixed` Windows symlink): RIGHT.** All four existing aliases are already git symlinks; making only `swarm-mixed` different creates inconsistency, and replacing all five belongs in its own task. Documenting the symlink requirement and the `bin/swarm mixed` Windows fallback in `README.md` is the right scope.

---

## D. Unverified Items

- **UNVERIFIED: could not run** `.venv/bin/python -m pytest -q` or `.venv/bin/ruff check .` on `b32a57e`.
- **UNVERIFIED: could not run** `load_spec(PRESETS["mixed"], ModelSpec("m", 0, 0))` (cannot inspect `load_spec` in this diff to confirm it ignores `"needs_models": 4` or how `default_model` prices interact with unpriced `mixed` entries).
- **UNVERIFIED: could not run** B1's proposed test on `b32a57e` to verify failure before and pass after.
- **UNVERIFIED: could not inspect or run** files omitted from the pasted diff: the skill file (`.claude/skills/evoharness-swarm/SKILL.md` / `.cursor/...`), `AGENTS.md`, `scripts/install-agent-skills.sh`, and `docs/plans/reviews/2026-11-27-six-fixes/wp2-real-run-2026-11-28.md` (nor the live 4-model Ollama run on `rog`, which reportedly produced a wrong answer in 1,150 s).
- **UNVERIFIED: could not run** native Windows behavior for `bin/swarm`, `bin/swarm-mixed`, or `~` expansion.

---

VERDICT: GO WITH CHANGES

1. **Change B2 to identity by model name alone** (`model["name"].lower()`), remove `default_api_base` from `_identity`/`validate_mixed`/`resolve_mixed_models`/`cli.py`, replace `test_same_name_on_a_different_endpoint_is_a_different_model` with a test asserting rejection of same-name entries across different endpoints, and add a one-line README note that provider-prefix aliases (`ollama/m` vs `ollama_chat/m`) are not resolved.
2. **Implement B1** (`bin/swarm` `is not None` checks for `args.models` and `args.models_file`) with `Wrapper` tests covering `--models ""`, `--models-file ""`, and passing both flags when one is empty.
3. **Fix A2's cost test (`test_a_models_file_supplies_endpoints_keys_and_prices`)** to return distinct `(prompt_tokens, completion_tokens)` per model call so permuting model-to-price attribution fails the assertion.
4. **Resolve bare strings in `models.json`:** either document bare string entries in `README.md` (and the WP2 contract/fix plan) or reject them in `_entry()` so code and docs match.
5. **Close the remaining test gaps:** implement B3 (`load_spec(PRESETS["mixed"], ModelSpec("m", 0, 0))`), add `True`/`False` price cases to `test_unknown_fields_bad_names_and_bad_prices_are_rejected`, add `--preset committee --models-file ""` to `test_misconfiguration_fails_before_any_model_call`, and test `models_file=""` when a valid env/home file exists so non-fallthrough is proven.
6. **Implement B4's README line** noting symlink support / `bin/swarm mixed` on Windows.
7. **Fix plan accuracy before archiving:** correct the A11 path (`docs/plans/reviews/...`), confirm whether the 2026-11-28 live run exercised `b32a57e` and why a 1,150 s wrong answer satisfies the WP2 verification gate (or re-run on `b32a57e`), and note the partial-pricing behavior (A1) and identifier-shaped secret caveat (A5, e.g. `AIzaSy...` / `sk_live_...`).
