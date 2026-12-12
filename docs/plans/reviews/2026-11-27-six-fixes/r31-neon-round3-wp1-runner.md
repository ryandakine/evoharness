### Verification of Round-3 Fixes

- **Z1 — fixed** (`live_stage` in `benchmarks/run.py`):
  - Loads via `/api/chat` with `messages=[]`, `keep_alive=-1`, `options={'num_ctx': model.num_ctx}`, top-level `truncate=False`, `shift=False`, `stream=False`, and top-level `think` only when `model.think is not None`; post-load `check_residency(ollama('/api/ps'), ...)` is unchanged.
  - **Tests:** `test_z1_live_stage_chat_load` would fail offline if the fix were removed (strict equality check on `/api/chat` and the full request payload across `think` in `[False, True, None]`). `test_z1_live_first_call_keeps_model_loaded` is properly gated on `EVOHARNESS_OLLAMA == 'http://localhost:11434'` (skipped offline) and would fail on the rig if the fix were removed (polls `/api/ps` every `0.1` s during a live `APIBackend.complete` call and asserts `reading.get('models')` is never empty).

- **Z2 (r30 M1) — fixed** (`Runner.provider_complete` and `calibrate` `finally:` block in `benchmarks/run.py`):
  - `provider_complete` wraps only `check_residency(...)` in `except ValueError` -> `ResidencyError`; transport errors (`TimeoutError`, `URLError`) and even `json.JSONDecodeError` (a `ValueError` subclass from `ollama()`) stay outside that block and raise `EvidenceError('GPU residency evidence unavailable; ...')`. `calibrate`'s `finally:` preserves a primary `EvidenceError` if cleanup `unload()` also fails during an outage.
  - **Tests:** `test_z2_monitor_failure_classification` would fail if removed (exact `type(caught.value) is ...` and `__cause__` checks across `before`/`watch`/`after` and `timeout`/`connection`/`invalid_json`/`residency`). `test_z2_monitor_transport_stops_phase` would fail if either the `provider_complete` classification or `calibrate`'s `finally:` guard were removed (checks exit code `1`, stderr message, exact `s.loads` without context lowering in `calibrate` or candidate disqualification in `select`, and unchanged `dev-decision.json` selection).

- **Z3 (r30 M2) — fixed** (`main` base-fit loop in `benchmarks/run.py`):
  - `except ResidencyError:` now sets `gpu_ceiling = context`, breaks only when `context <= original.num_ctx`, and continues otherwise, so a `2048`-calibrated candidate that fails prompt fit at `2048` and hits `ResidencyError` at `8192` still tries `4096` before being ruled out.
  - **Tests:** `test_z3_base_fit_tries_remaining_context` would fail if removed (both `fits_4096=True` and `False` assert `[2048, 8192, 4096]` are loaded and recorded in `base_fit`, with calibration updated / decision invalidated when `4096` passes and `model0` disqualified only when `4096` also fails).

### Regressions

- **LOW** — `main` base-fit `except ResidencyError:` (`benchmarks/run.py`): For a `4096`-calibrated candidate (`contexts = [4096, 8192, 2048]`), if `4096` fails `probe_fit` while `validate_fit` is `True` (`prompt_floor` remains `0`) and `8192` then raises mid-call `ResidencyError`, `context <= original.num_ctx` (`8192 <= 4096`) is `False`, so `continue` advances to `2048` and raises `ValueError('base-fit would lower context; full recalibration required before selection')` instead of breaking and disqualifying the candidate as HEAD did (matching the pre-existing behavior of the sibling `except ValueError:` branch).
  - **One-line fix:** Change `if context <= original.num_ctx:` to `if not any(max(original.num_ctx, prompt_floor) < c < context for c in contexts):`.

UNVERIFIED: could not run

COMMIT
