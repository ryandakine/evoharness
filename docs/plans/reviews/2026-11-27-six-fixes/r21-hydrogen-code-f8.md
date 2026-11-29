exit 0
2092 /home/ryan/tmp-neon-out-f8c.md
### (a) Contract vs. diff
Nothing missing or done differently.
- `src/evoharness/cli.py` (`load_spec`): reads `needs_models = data.get("needs_models", 0)` and raises `ValueError("'needs_models' must be a nonnegative integer")` when `needs_models` is a `bool`, not an `int`, or `< 0`, before `len(set(node_models)) < needs_models`.
- `tests/test_cli.py`: covers all seven `load_spec` rejection cases (`"4"`, `None`, `[]`, `True`, `False`, `-1`, `1.5`), the `--spec` CLI exit-2 / zero-call test with `"needs_models": "4"`, the `needs_models=0` regression test, and `test_presets_are_valid_specs` asserting `"needs_models"` on `PRESETS["mixed"]` and building the expected message from `preset['needs_models']`.

### (b) Unrequested changes
None. Every hunk in `src/evoharness/cli.py` and `tests/test_cli.py` maps directly to the F8 addendum.

### (c) Bugs and test validity
No bugs found.
- In `load_spec`, checking `isinstance(needs_models, bool)` before `isinstance(needs_models, int)` properly rejects booleans, `not isinstance(needs_models, int)` rejects `None`/`str`/`list`/`float` before the `< 0` comparison (avoiding `TypeError`), and `needs_models < 0` rejects negative integers while allowing `0` and omitted keys.
- In `_assert_invalid_needs_models`, the fixture uses two distinct models (`[0, 1]` across `["provider/a", "provider/b"]`), ensuring `True` (`1`), `False` (`0`), `-1`, and `1.5` would have silently loaded prior to the fix rather than raising `ValueError`, while `"4"`, `None`, and `[]` would have raised `TypeError`. All eight new failure tests can fail and verify the exact anchored message (plus exit code `2` and zero completion calls via `--spec`).
- `test_needs_models_zero_loads` fails if `0` is mistakenly rejected (e.g., `<= 0`).
- `test_presets_are_valid_specs` uses an unescaped `f"this swarm needs {preset['needs_models']} different models, one per agent"` in `assertRaisesRegex`, which is fine here since `preset['needs_models']` is an integer.

VERDICT: COMMIT

1. No fixes required; all F8 addendum requirements are implemented and covered by valid tests.
