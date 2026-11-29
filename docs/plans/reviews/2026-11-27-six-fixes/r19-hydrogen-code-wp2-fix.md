### (a) Plan items F1–F7 and "Gates and verification" audit

#### Fix-by-fix check against the plan

- **F1. Model identified by name alone** — Implemented as planned.
  - `src/evoharness/mixed.py`: `_identity` returns `model["name"].lower()` with a leading `ollama_chat/` folded to `ollama/`. `default_api_base` is removed from `_identity`, `validate_mixed`, `resolve_mixed_models`, and the call in `src/evoharness/cli.py`.
  - Docstring on `validate_mixed` and `README.md` include the exact alias rule and limitation text.
  - Note: Whether any callers outside the pasted diff still pass `default_api_base=` is **UNVERIFIED: could not run** (author claims 203 passed, 283 subtests passed).

- **F2. `bin/swarm` forwards empty model flags** — Implemented as planned.
  - `bin/swarm`: `--models` and `--models-file` checks changed from truthiness to `is not None`.
  - Note: `bin/swarm`'s `argparse` defaults for `args.models` / `args.models_file` are outside the diff hunk (**UNVERIFIED: could not run**).

- **F3. No value from the user's file in the "not set" error** — Implemented as planned.
  - `src/evoharness/mixed.py`: `validate_mixed` now raises `"mixed model {k}: the environment variable named in 'api_key_env' is not set"`.
  - `tests/test_mixed.py`: `test_a_named_key_variable_must_be_set_before_any_request` and `test_a_missing_key_variable_fails_before_any_model_call` updated to assert the new message (and non-echo of `ABSENT_KEY`).

- **F4. Template needing several models cannot run on one** — Implemented as planned, with one validation gap noted in (c).
  - `src/evoharness/cli.py`: `PRESETS["mixed"]` comment updated; `load_spec` checks `needs_models = data.get("needs_models", 0)` and raises `ValueError(f"this swarm needs {needs_models} different models, one per agent")` when `len(set(node_models)) < needs_models`.
  - `tests/test_cli.py`: `test_presets_are_valid_specs` checks the `ValueError` for presets with `"needs_models"`; `test_mixed_is_listed_and_still_loads_as_a_plain_spec` renamed to `test_mixed_is_listed_and_uses_the_committee_roles`.

- **F5. Prices: huge integers, booleans** — Implemented as planned.
  - `src/evoharness/mixed.py` (`_entry`): wraps the finite/type/nonnegative check in `try ... except OverflowError: valid_price = False`, raising the standard `"mixed model {k}: '{key}' must be a finite, nonnegative number"` `ValueError`. Since `math.isfinite` converts integers to float, any integer overflowing float raises `OverflowError` before `out[key] = float(value)`.

- **F6. Tests that did not pin what they claimed** — Implemented as planned.
  - `tests/test_mixed.py`: `test_a_models_file_supplies_endpoints_keys_and_prices` now assigns distinct prime token counts `(11, 3)`, `(23, 7)`, `(37, 13)`, `(53, 19)` per model in `FOUR`.
  - `Command` misconfiguration table adds `(["--preset", "committee", "--model", "m", "--models-file", "", "--prompt", "p"], "mixed")`.
  - `Resolution` adds `test_an_empty_file_flag_does_not_fall_through_to_env_or_home`.

- **F7. Documentation** — Implemented as planned.
  - `README.md` covers: bare string vs. object entries, all allowed fields and their types (`name`, `api_base`, `api_key_env`, `price_in`, `price_out`), refusal of unknown fields and booleans, `--price-in`/`--price-out` fallback vs. explicit `0`, partial pricing estimate and `"Cost tracking disabled"`, refusal of `--models`/`--models-file` on other presets, F1 alias rules/limits, and `swarm-*` symlinks / Windows note.

#### Test-by-test check against "Gates and verification"

- **Full suite & linter** (`.venv/bin/python -m pytest -q`, `.venv/bin/ruff check .`): **UNVERIFIED: could not run** (author reports 203 passed, 283 subtests passed, ruff clean).
- **Tests that must fail on `b32a57e` and pass after**:
  - F1 same-name-across-endpoints (solver and judge): `test_same_name_on_a_different_endpoint_is_rejected_for_solvers`, `test_same_name_on_a_different_endpoint_is_rejected_for_the_judge` in `tests/test_mixed.py`. Present; execution **UNVERIFIED: could not run**.
  - F1 `ollama`/`ollama_chat` pair: `test_ollama_and_ollama_chat_are_the_same_model` (tests both solver-solver and solver-judge) and `test_ollama_chat_names_are_preserved_for_the_provider` in `tests/test_mixed.py`. Present; execution **UNVERIFIED: could not run**.
  - F2 all four wrapper cases: `test_empty_models_is_forwarded`, `test_empty_models_file_is_forwarded`, `test_both_flags_are_forwarded_when_models_is_empty`, `test_both_flags_are_forwarded_when_models_file_is_empty` in `tests/test_mixed.py` (`Wrapper`). Present; execution **UNVERIFIED: could not run**.
  - F3 non-echo assertion: `test_an_identifier_shaped_pasted_key_is_not_echoed` in `tests/test_mixed.py`. Present; execution **UNVERIFIED: could not run**.
  - F4 two rejection cases (unit and `--spec`, exit 2, zero calls):
    - Unit: `test_presets_are_valid_specs` (bare template) and `test_mixed_template_requires_explicit_model_assignments` (template + 4-entry `models` table with integer nodes) in `tests/test_cli.py`.
    - `--spec`: `test_mixed_template_via_spec_fails_before_any_model_call` (both bare template and template + `models` table, asserts exit `2` and `self.completion.assert_not_called()`). Present; execution **UNVERIFIED: could not run**.
  - F5 huge integer on both fields: `test_huge_input_price_is_rejected_with_the_normal_price_error`, `test_huge_output_price_is_rejected_with_the_normal_price_error`, and `test_huge_prices_fail_before_any_model_call` in `tests/test_mixed.py`. Present; execution **UNVERIFIED: could not run**.
- **Regression tests (pass before and after, mutation-proven)**:
  - F1 name-case cases: `test_spelling_tricks_do_not_make_one_model_look_like_two` in `tests/test_mixed.py`. Present; mutation proof **UNVERIFIED: could not run**.
  - F4 positive routing: `test_mixed_template_with_four_assigned_models_loads` and `test_mixed_template_via_spec_routes_four_different_models` in `tests/test_cli.py` (`--preset mixed --models a,b,c,d` unchanged, outside diff). Present; mutation proof **UNVERIFIED: could not run**.
  - F5 booleans: `test_boolean_prices_are_rejected` (`True` and `False` on `price_in` and `price_out`) in `tests/test_mixed.py`. Present; mutation proof **UNVERIFIED: could not run**.
  - All of F6: `test_a_models_file_supplies_endpoints_keys_and_prices`, `("--preset", "committee", ..., "--models-file", "", ...)`, and `test_an_empty_file_flag_does_not_fall_through_to_env_or_home` in `tests/test_mixed.py`. Present; mutation proof **UNVERIFIED: could not run**.

---

### (b) Anything in the diff the plan did not ask for

Nothing. Every change across `README.md`, `bin/swarm`, `src/evoharness/cli.py`, `src/evoharness/mixed.py`, `tests/test_cli.py`, and `tests/test_mixed.py` corresponds directly to F1–F7.

---

### (c) Bugs, test issues, and README mismatches

1. **Bug in `src/evoharness/cli.py` (`load_spec`): unvalidated `needs_models` crashes with `TypeError` instead of `ValueError`.**
   ```python
   needs_models = data.get("needs_models", 0)
   if len(set(node_models)) < needs_models:
       raise ValueError(f"this swarm needs {needs_models} different models, one per agent")
   ```
   `load_spec`'s contract is `Raises ValueError with a readable message`, and `main()` only catches `(OSError, ValueError)` when loading a user `--spec` JSON file. If a spec file has `"needs_models": null`, `"needs_models": "4"`, or `"needs_models": []`, `len(set(node_models)) < needs_models` raises an unhandled `TypeError` instead of exiting 2 cleanly. Also, `"needs_models": true` passes as `1` (since `bool` subclasses `int`) rather than being rejected as invalid. Validate `if isinstance(needs_models, bool) or not isinstance(needs_models, int) or needs_models < 0: raise ValueError("'needs_models' must be a nonnegative integer")`.

2. **Minor test fragility in `tests/test_cli.py` (`test_presets_are_valid_specs`):**
   - The `needs_models` branch hardcodes `"4"` in `assertRaisesRegex(ValueError, "this swarm needs 4 different models, one per agent")` rather than `f"this swarm needs {preset['needs_models']} different models, one per agent"`.
   - It dispatches on `if "needs_models" in preset:` without asserting `mixed` actually has `needs_models` (though `test_mixed_template_requires_explicit_model_assignments` and `test_mixed_template_via_spec_fails_before_any_model_call` would still catch accidental removal).

3. **New tests check out against the visible diff (runtime UNVERIFIED: could not run):**
   - `test_a_models_file_supplies_endpoints_keys_and_prices` uses distinct primes for token counts (`11, 3, 23, 7, 37, 13, 53, 19`) and powers of 10 for prices (`(1, 2)` through `(1000, 2000)`), so swapping prices across models or swapping `price_in`/`price_out` changes the expected total (`0.097687`, exact at 6 decimal places). Note: `FOUR`, `reply`, `self.names` (in `Resolution`), and `test_a_models_file_supplies_endpoints_keys_and_prices`'s `--parallel` setup are outside the diff hunk and **UNVERIFIED: could not run**.
   - `test_mixed_template_via_spec_routes_four_different_models` passes `--parallel 1` so `call_args_list` order `["a", "b", "c", "d"]` is deterministic.

4. **README vs. code:**
   - Everything in the `README.md` diff matches `src/evoharness/mixed.py` (`_entry`, `_identity`, `validate_mixed`, `resolve_mixed_models`) and `src/evoharness/cli.py`.
   - Behavior implemented outside the pasted diff (`--price-in`/`--price-out` fallback in `_model_from`, `"Cost tracking disabled"` and partial pricing in report output, judge prompt masking) is **UNVERIFIED** from the pasted code alone.

---

VERDICT: COMMIT AFTER FIXES

1. Validate `needs_models` in `src/evoharness/cli.py` (`load_spec`) so `None`, booleans, negative integers, or non-integer values raise `ValueError` instead of an uncaught `TypeError` (and add a unit/`--spec` test covering invalid `needs_models` values).
2. Re-run `.venv/bin/python -m pytest -q`, `.venv/bin/ruff check .`, and the required mutation checks in a writable shell after applying the fix above.
