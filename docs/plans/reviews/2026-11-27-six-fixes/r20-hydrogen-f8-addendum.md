### 1. Coverage of r19
- **r19 #1 (validation + tests):** Fully answered, nothing weakened. Checking `bool`, non-`int`, and `< 0` before `len(set(node_models)) < needs_models` matches the finding, and both unit tests and a `--spec` exit-2 / zero-call test are planned.
- **r19 #2 (`test_presets_are_valid_specs` fragility):** Fully answered. Building the regex from `preset["needs_models"]` and asserting `"mixed"` has it covers both halves of the note.
- **One minor gap in Gates:** r19 action #2 asked to re-run the full `pytest`, `ruff`, and mutation checks after fixing. F8 only implies testing during `build` without stating full-suite + `ruff` re-run explicitly.

### 2. Correctness, "Could break", and Test Validity
- **Change:** Right. Note that `"1.0"`/`1.0` (float) is also rejected by `not isinstance(..., int)`, matching the `"nonnegative integer"` message.
- **"Could break" is slightly overstated:** `"no spec that worked changes"` is false for malformed specs that previously slipped through:
  - `true` (on any valid spec, since `nodes` is non-empty so `len(set(node_models)) >= 1`), `false` (`== 0`), `-1`, and floats `<= len(set(node_models))` (e.g. `1.5` with `>= 2` distinct models) **loaded cleanly before** and will now **exit 2**. Breaking those is intended, just state it accurately instead of claiming nothing that worked changes.
- **Fail tests on current code:** Every listed test really fails on the built F1–F7 code:
  - `"4"`, `None`, `[]`: raise `TypeError` at `cli.py:154`, not `ValueError` (and `--spec` with `"4"` crashes past `main()`'s `except (OSError, ValueError)` instead of exiting 2).
  - `True`, `-1`: since `load_spec` already rejects empty `nodes`, `len(set(node_models)) >= 1`, so `< 1` (`True`) and `< -1` are always `False` and `load_spec` returns without error.
  - `1.5`: on a 1-model spec it raises `ValueError("this swarm needs 1.5 different models...")` (fails the planned message assertion); on a `>= 2`-model spec it loads without error.
- **Regression test:** `needs_models: 0` loads cleanly both before and after.

### 3. Anything Missing
- **Values:** Add `False` to the invalid-value cases alongside `True` (it silently passes as `0` today).
- **Other code paths:** None exposed to user input. The only other read in `src/` is `cli.py:290` (`PRESETS[args.preset].get("needs_models")`), which is gated by `not args.spec` and only reads built-in `PRESETS`.

---

VERDICT: GO WITH CHANGES

1. Correct F8's "Could break" note: `true`, `false`, negative integers, and floats `<= len(set(node_models))` previously loaded silently and will now exit 2.
2. Add `False` to the `load_spec` invalid-value test cases alongside `True`.
3. State explicitly in F8's build gate to re-run `.venv/bin/python -m pytest -q`, `.venv/bin/ruff check .`, and confirm the new fail tests fail on the unpatched F1–F7 tree before applying F8.
