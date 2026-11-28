1. **Missing or different from WP2** (plan: `docs/plans/2026-11-27-six-fixes.md:60–73`):

- **Medium:** “Model list source, in order: `--models-file PATH`…” — [mixed.py:92](/home/osi/evoharness/src/evoharness/mixed.py:92) gives `--models` precedence even when an explicit file is supplied; files also accept strings instead of documented objects. Fix: make the flags mutually exclusive and document accepted forms.
- **High:** “at least two distinct solver models; the judge is not one of the solvers” and “Errors name the missing piece and never print file contents.” Both are violated; reproductions below.
- **Medium:** “**Tests:** resolution order; each validation error; per-node models reach the backend; cost summed per model; wrapper routing.” [test_mixed.py:182](/home/osi/evoharness/tests/test_mixed.py:182) checks only positive cost; validation coverage is incomplete. Fix: assert exact heterogeneous totals and cover the failures below.
- **Medium:** “**Verify:** `evoharness --preset mixed --models …` on four Ollama models on the rig, one real prompt.” No verification evidence appears in this diff; I did not perform it. Complete and record this gate.

2. **Unrequested additions — low:** [mixed.py:21](/home/osi/evoharness/src/evoharness/mixed.py:21) adds string entries and unknown-field/type/price restrictions; [cli.py:75](/home/osi/evoharness/src/evoharness/cli.py:75) deliberately permits loading `mixed` directly as a single-model spec; [cli.py:288](/home/osi/evoharness/src/evoharness/cli.py:288) rejects mixed flags on other presets; [swarm:112](/home/osi/evoharness/bin/swarm:112) adds `--mixed`. Installer and AGENTS updates extend integration beyond the named files. Fix: document these decisions; remove the single-model fallback.

3. **Owner-request drift — high:** [plan:60](/home/osi/evoharness/docs/plans/2026-11-27-six-fixes.md:60) specifies three solvers plus judge. The owner’s quoted recommendation names **four solvers**—Kimi, Grok, Gemini, local—plus a different judge. It also permits only two distinct solver models. Fix: reconcile this explicitly, or implement five entries with four distinct solvers.

4. **Reproduced bugs** (offline, mocked provider):

- **High — [mixed.py:56](/home/osi/evoharness/src/evoharness/mixed.py:56):** `["a","b","c",{"name":"a","api_base":"http://localhost:11434"}]` with that global endpoint runs solver and judge on identical routes. Endpoint variants also admit four identical model names. Fix: compare model identities independently of endpoint spelling.
- **High — [mixed.py:31](/home/osi/evoharness/src/evoharness/mixed.py:31), [mixed.py:65](/home/osi/evoharness/src/evoharness/mixed.py:65):** unknown property names and mistaken credential values in `api_key_env` appear verbatim in stderr. The inherited [cli.py:363](/home/osi/evoharness/src/evoharness/cli.py:363) exception path also prints provider errors containing credentials, including under `--json`. Fix: validate variable identifiers, suppress arbitrary field text, and redact credential values from exceptions.
- **Medium — [mixed.py:45](/home/osi/evoharness/src/evoharness/mixed.py:45):** NaN/Infinity prices pass and produce nonfinite JSON costs. Fix: require `math.isfinite`.
- **Medium — [cli.py:269](/home/osi/evoharness/src/evoharness/cli.py:269):** priced entries still print “Cost tracking disabled.” Fix: inspect resolved model prices.
- **Low — [mixed.py:93](/home/osi/evoharness/src/evoharness/mixed.py:93):** `a,b,c,judge,` passes despite an empty fifth entry. Fix: reject empty tokens.
- **Medium — [swarm-mixed:1](/home/osi/evoharness/bin/swarm-mixed:1):** executing its symlink-disabled checkout contents raises `NameError`; an existence test misses this Windows case. Fix: ship a portable launcher. Native Windows remains unverified; simulated Windows home expansion correctly used USERPROFILE. Existing solo/pipeline/committee/debate smoke runs showed no regression.

5. **Weak tests — medium:** [test_mixed.py:49](/home/osi/evoharness/tests/test_mixed.py:49) endorses the identity bug; line 182 passes with incorrect positive totals; line 265 passes for an unusable alias. Fix: assert rejection, exact totals, and actual launcher execution.

6. Required commands, both exit 2:

```text
$ uv run --no-project --with pytest --with-editable . python -m pytest -q
error: Could not acquire lock
  Caused by: Could not create temporary file
  Caused by: Read-only file system (os error 30) at path "/home/osi/.cache/uv/.tmpJNXZxb"

$ uvx ruff check .
error: Could not acquire lock
  Caused by: Could not create temporary file
  Caused by: Read-only file system (os error 30) at path "/home/osi/.cache/uv/.tmp5l6ZUQ"
```

UNVERIFIED: could not run

Fallback installed tools, with writes disabled: validation/wrapper subset:

```text
13 passed, 10 subtests passed in 0.03s
```

Ruff with `--no-cache`:

```text
All checks passed!
```

VERDICT: COMMIT AFTER FIXES

