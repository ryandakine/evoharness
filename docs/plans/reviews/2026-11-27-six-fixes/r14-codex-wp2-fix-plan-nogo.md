The fix is incomplete. The owner’s four-model decision resolves the solver-count dispute, but several review findings remain open, and Part B proposes preserving two behaviors the reviews challenged.

I verified branch `plan/benchmark-mixed-committee` and HEAD `b32a57e97c85804250868ab28a70f372239a4524`. No files were changed. The fix-plan file was already untracked.

**A. Plan review**

The retrospective document acknowledges the process violation correctly. It cannot substitute for the missing pre-build plan review. Its opening statement that the findings “were fixed” should say “were partially addressed.”

The following assessment uses the named tests in [test_mixed.py](/home/osi/evoharness/tests/test_mixed.py). Where noted, I tested mutations in memory without editing source files.

| Row | Change and risk assessment | Does the named test detect a reversal? |
|---|---|---|
| **A1** | Implemented correctly. The reporting change affects every preset and custom specs, as disclosed. | **Yes, demonstrated:** restoring the CLI-price-only predicate fails the named test. Custom-spec reporting is not separately exercised by it. |
| **A2** | All four models now have different prices and an exact total is asserted. However, r11 explicitly requested different token counts too; every mocked call still reports 10 input/5 output tokens. “Test only” is accurate. | **Incomplete:** swapping input/output prices fails, but rotating prices between models **passes**, demonstrated in memory. Equal usage makes the sum insensitive to that mistake. Reverting the stronger test itself would simply restore weak coverage. |
| **A3** | Implemented in the resolver rather than argparse. That satisfies the amended contract for direct CLI calls. The stated compatibility change is accurate, but the wrapper’s empty-value handling creates an exception. | The named resolver and CLI tests exercise rejection and would catch removal of the check. They do not cover both flags passing through the wrapper with one empty. |
| **A4** | Three distinct normalized **routes** are required, not necessarily three distinct models. The specified case/slash/default-endpoint fixes exist. B2 remains a substantive part of the original finding, not merely optional hardening. The risk column omits lowercasing case-sensitive URL paths. | **Yes for the listed checks:** reverting solver distinctness, name normalization, or default-endpoint handling caused failures. **No for overall model diversity:** another test explicitly accepts identical model names on different endpoints. |
| **A5** | Identifier validation exists, but “the error does not repeat the value” is only true for values rejected by that regex. A credential-shaped value containing only valid identifier characters reaches the missing-variable error and is echoed. | Removing identifier validation fails the named test. The surviving identifier-shaped credential case is absent. The plan overstates closure. |
| **A6** | Implemented: unknown field names are not echoed. The usability tradeoff is accurately disclosed. | **Yes, demonstrated:** restoring the offending-field echo fails the test. |
| **A7** | Finite/nonnegative checks and boolean rejection exist. “None expected” omits newly rejected inputs and conversion overflow. An oversized integer raises uncaught `OverflowError`, rather than a configuration error. | Removing finite checks fails. Removing boolean rejection **passes**, demonstrated. Oversized integers are untested. |
| **A8** | Implemented for the direct CLI/resolver, including empty names, empty file flags, and both tilde paths. Incomplete for `bin/swarm`, exactly as B1 admits. “None expected” should acknowledge scripts that previously relied on empty-value fallback now failing. | The tests cover the direct cases and would catch their reversions. They do not protect wrapper forwarding of empty values. |
| **A9** | Implemented as described: model-free mocked replies and assertions against all four names. “Test only” is accurate. | The stronger assertions detect those literal names in the inspected judge prompt. Reverting the test itself restores weak coverage; it does not cause another test to fail. |
| **A10** | Implements r11’s POSIX symlink-resolution assertion. It does **not** implement r12’s actual-launcher-execution request or solve Windows. The limitation is disclosed. | Detects an existing POSIX stub pointing nowhere useful. Windows still checks existence only. Reverting the assertion itself would pass. |
| **A11** | The cited write-up exists and records four calls, a wrong answer, and 1,150 seconds. It provides recorded routing-smoke evidence, not evidence of useful committee performance. | No automated test. I did not independently repeat the live run. Task 20 exists and is pending. |
| **A12** | Correct disposition given the owner’s explicit November 29 decision: three solvers plus a judge. | No code change or regression test required for the owner decision. |

Other plan omissions and weakened dispositions:

- **Undocumented input extensions:** r12 requested documentation of string entries and the extra schema restrictions. The plan does not explicitly resolve that request.
- **Provider credential leakage:** Task 19 exists but is pending, with empty plan/test-strategy fields. Creating that task does not close r12’s high-severity finding.
- **Single-model fallback:** B3 converts r12’s “remove” request into a proposal to entrench it with a test.
- **README providers:** Keeping a generic example is reasonable; Ryan’s private deployment configuration is explicitly separate. This is a documented decision to decline r11’s suggestion, not implementation of it.
- **Verification wording:** “B1’s new test fails … and passes after” must be labeled an acceptance criterion, not completed evidence while Part B remains unbuilt.

**B. Code review of the fix**

**(a) Findings missing or implemented differently**

1. **High — Distinct endpoints still substitute for distinct models.**  
   [_identity](/home/osi/evoharness/src/evoharness/mixed.py:57) accepts a repeated model when its endpoint changes. I reproduced both solver duplication and judge duplication using `localhost` versus `127.0.0.1`, plus acceptance of `ollama/m` and `ollama_chat/m`. This leaves the central diversity guarantee incomplete.

2. **High — A5 only partially prevents credential echo.**  
   [The missing-variable error](/home/osi/evoharness/src/evoharness/mixed.py:82) interpolates the supplied `api_key_env`. With a synthetic identifier-shaped credential, the CLI exited 2, made zero calls, and echoed the sentinel. Identifier syntax cannot distinguish a variable name from every possible credential. Identify the entry and field without echoing the arbitrary value.

3. **High — Provider errors still expose credentials.**  
   [The exception handler](/home/osi/evoharness/src/evoharness/cli.py:373) prints the exception verbatim. Mocked provider exceptions containing a synthetic credential reached stderr in both text and `--json` modes. This is inherited, explicitly deferred, and still unresolved.

4. **Medium — Empty wrapper flags still disappear.**  
   [Wrapper forwarding](/home/osi/evoharness/bin/swarm:175) drops empty values. It also defeats mutual exclusion when both flags were supplied but one is empty.

5. **Medium — Cost coverage remains weaker than r11 requested.**  
   The exact-total assertion passes with incorrect per-model price assignments. Different usage counts are necessary to catch that class of mistake.

6. **Single-model fallback and Windows launcher findings remain unresolved.**  
   Their proposed dispositions are assessed below. The recorded live-run requirement is addressed by a write-up, although not independently reverified here.

**(b) Work beyond WP2’s explicit requirements**

The code adds bare-string JSON entries, extra schema/type restrictions, rejection of mixed flags on other presets, and deliberate single-model loading of the mixed template.

The first three are reasonable implementation decisions if documented. The fallback contradicts the intended mixed-model behavior and r12’s explicit recommendation.

The `--mixed` convenience flag, installer loop, and AGENTS entries are small, coherent integration additions. Keeping them is reasonable. Taskmaster bookkeeping and the live-run follow-up are traceability work; they should not be described as completed fixes.

**(c) Additional defects and regressions**

- **Endpoint normalization can reject distinct routes.** Lowercasing the entire URL merges paths such as `https://host/ModelA` and `https://host/modela`. I reproduced their rejection as duplicate solvers. URL paths can be case-sensitive. This is an omitted compatibility risk of the normalization fix under its current endpoint-based policy.
- **Large integer prices escape validation as `OverflowError`.** A model entry with `price_in = 10**400` causes `math.isfinite()` to raise; the CLI catches `ValueError` and `OSError`, not this exception. I reproduced the uncaught exception before any provider call. Convert/check safely and return the normal configuration error. The absent pre-fix snapshot prevents attributing this specifically to the remediation rather than the original WP2 implementation.

**C. Part B dispositions**

| Item | Assessment |
|---|---|
| **B1** | **Approve with a stronger test.** Use `is not None` for both flags. Test each empty value and both-flags combinations with either value empty. “Nothing that worked” is inaccurate: formerly successful fallback invocations will intentionally become errors. |
| **B2** | **Choose identity by model name alone.** Different servers do not establish different model reasoning or blind spots. Rejecting repeated names across hosts better matches the contract and avoids DNS-dependent validation. A genuinely different model exposed under the same generic name should use a distinct configured name. This still cannot detect arbitrary aliases: address the identified Ollama prefix equivalence explicitly and document the remaining alias limitation without claiming that name comparison proves different underlying weights. |
| **B3** | **Reject as proposed.** Adding a test to preserve the fallback is the opposite of r12’s requested fix. Require resolution before loading a `needs_models` template, and test rejection of the unresolved template. Update the generic preset-loading test accordingly. The existing [test_presets_are_valid_specs](/home/osi/evoharness/tests/test_cli.py:27) already exercises—and currently endorses—the one-model fallback, so the behavior is not wholly untested. |
| **B4** | **Documentation-only is acceptable with precise scope.** r11 explicitly allowed documenting POSIX-only behavior. The new alias nevertheless introduces another affected launcher; “not introduced by WP2” is too broad. Document the symlink requirement and offer the installed `evoharness --preset mixed …` command as the fallback. Do not present bare `bin/swarm mixed` as a verified native-Windows solution. Native Windows: **UNVERIFIED: could not run**. |

B3’s justification also needs correction: the ordinary `--preset mixed` route forces resolution, but `--spec` does not. With an in-memory file containing `PRESETS["mixed"]`, I reproduced exit 0 and four calls using one model.

**D. Commands and reproductions**

I disabled bytecode and pytest cache writes. The requested full pytest invocation failed before collection, exit 1:

```text
$ PYTHONDONTWRITEBYTECODE=1 PYTEST_ADDOPTS='-p no:cacheprovider' .venv/bin/python -m pytest -q
Traceback (most recent call last):
  File "<frozen runpy>", line 198, in _run_module_as_main
  File "<frozen runpy>", line 88, in _run_code
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/pytest/__main__.py", line 9, in <module>
    raise SystemExit(_console_main())
                     ^^^^^^^^^^^^^^^
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/_pytest/config/__init__.py", line 286, in _console_main
    code = _main(prog=_get_prog_name(sys.argv))
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/_pytest/config/__init__.py", line 253, in _main
    config = _prepareconfig(new_args, plugins, prog=prog)
             ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/_pytest/config/__init__.py", line 443, in _prepareconfig
    config: Config = pluginmanager.hook.pytest_cmdline_parse(
                     ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/pluggy/_caller.py", line 197, in __call__
    return self._hookexec(
           ^^^^^^^^^^^^^^
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/pluggy/_manager.py", line 183, in _hookexec
    return self._inner_hookexec(hook_name, methods, kwargs, firstresult)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/pluggy/_execution.py", line 195, in _multicall
    raise exception
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/pluggy/_execution.py", line 167, in _multicall
    teardown.throw(exception)
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/_pytest/helpconfig.py", line 126, in pytest_cmdline_parse
    config = yield
             ^^^^^
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/pluggy/_execution.py", line 147, in _multicall
    res = hook_impl.function(*args)
          ^^^^^^^^^^^^^^^^^^^^^^^^
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/_pytest/config/__init__.py", line 1397, in pytest_cmdline_parse
    self.parse(args)
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/_pytest/config/__init__.py", line 1791, in parse
    self.hook.pytest_load_initial_conftests(
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/pluggy/_caller.py", line 197, in __call__
    return self._hookexec(
           ^^^^^^^^^^^^^^
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/pluggy/_manager.py", line 183, in _hookexec
    return self._inner_hookexec(hook_name, methods, kwargs, firstresult)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/pluggy/_execution.py", line 195, in _multicall
    raise exception
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/pluggy/_execution.py", line 167, in _multicall
    teardown.throw(exception)
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/_pytest/warnings.py", line 114, in pytest_load_initial_conftests
    return (yield)
            ^^^^^
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/pluggy/_execution.py", line 141, in _multicall
    next(function_gen)  # first yield
    ^^^^^^^^^^^^^^^^^^
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/_pytest/capture.py", line 170, in pytest_load_initial_conftests
    capman.start_global_capturing()
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/_pytest/capture.py", line 779, in start_global_capturing
    self._global_capturing = _get_multicapture(self._method)
                             ^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/_pytest/capture.py", line 720, in _get_multicapture
    return MultiCapture(in_=FDCapture(0), out=FDCapture(1), err=FDCapture(2))
                                              ^^^^^^^^^^^^
  File "/home/osi/evoharness/.venv/lib/python3.12/site-packages/_pytest/capture.py", line 493, in __init__
    TemporaryFile(buffering=0),
    ^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/home/osi/.local/share/uv/python/cpython-3.12.14-linux-x86_64-gnu/lib/python3.12/tempfile.py", line 631, in TemporaryFile
    prefix, suffix, dir, output_type = _sanitize_params(prefix, suffix, dir)
                                       ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/home/osi/.local/share/uv/python/cpython-3.12.14-linux-x86_64-gnu/lib/python3.12/tempfile.py", line 126, in _sanitize_params
    dir = gettempdir()
          ^^^^^^^^^^^^
  File "/home/osi/.local/share/uv/python/cpython-3.12.14-linux-x86_64-gnu/lib/python3.12/tempfile.py", line 315, in gettempdir
    return _os.fsdecode(_gettempdir())
                        ^^^^^^^^^^^^
  File "/home/osi/.local/share/uv/python/cpython-3.12.14-linux-x86_64-gnu/lib/python3.12/tempfile.py", line 308, in _gettempdir
    tempdir = _get_default_tempdir()
              ^^^^^^^^^^^^^^^^^^^^^^
  File "/home/osi/.local/share/uv/python/cpython-3.12.14-linux-x86_64-gnu/lib/python3.12/tempfile.py", line 223, in _get_default_tempdir
    raise FileNotFoundError(_errno.ENOENT,
FileNotFoundError: [Errno 2] No usable temporary directory found in ['/tmp', '/var/tmp', '/usr/tmp', '/home/osi/evoharness']
```

Full-suite result: **UNVERIFIED: could not run**. The traceback names the installed interpreter’s location; I did not invoke `uv`.

Ruff exited 0:

```text
$ .venv/bin/ruff check . --no-cache
All checks passed!
```

Read-only pytest subsets, using the same environment settings:

```text
$ .venv/bin/python -m pytest -q --capture=sys tests/test_mixed.py::Validation tests/test_mixed.py::Wrapper
uuu...uu...uuu...uuuuuuuuu.uuu.....                                      [100%]
15 passed, 20 subtests passed in 0.06s

$ .venv/bin/python -m pytest -q --capture=sys tests/test_cli.py::SpecLoading
uuuuuuuu...uuuuuu.                                                       [100%]
4 passed, 14 subtests passed in 0.04s
```

For B1, I invoked the existing `Wrapper.command_for()` helper, which captures the command without launching a provider. For B2, I called `validate_mixed()` directly:

```text
B1 --models empty: ['evoharness', '--prompt', 'q', '--preset', 'mixed', '--json']
B1 --models-file empty: ['evoharness', '--prompt', 'q', '--preset', 'mixed', '--json']
B1 both flags, file empty: ['evoharness', '--prompt', 'q', '--preset', 'mixed', '--models', 'a/one,b/two,c/three,d/judge', '--json']
B2 same-name host aliases accepted entries: 4
B2 judge host alias accepted entries: 4
B2 provider aliases accepted entries: 4
```

B2 inputs were respectively:

```python
[
    {"name": "ollama/m", "api_base": "http://localhost:11434"},
    {"name": "ollama/m", "api_base": "http://127.0.0.1:11434"},
    "c/three", "d/judge",
]
[
    {"name": "ollama/m", "api_base": "http://localhost:11434"},
    "b/two", "c/three",
    {"name": "ollama/m", "api_base": "http://127.0.0.1:11434"},
]
["ollama/m", "ollama_chat/m", "c/three", "d/judge"]
```

Additional in-memory verification used mocked file operations and provider replies. These are not a replacement for the filesystem-backed full suite:

```text
All mixed tests with in-memory file substitutes ran= 30 failures= 0 errors= 0
A1 reverted report predicate ran= 1 failures= 1 errors= 0
A2 wrong per-model price assignment ran= 1 failures= 0 errors= 0
A2 input/output prices swapped ran= 1 failures= 1 errors= 0
A7 boolean rejection removed ran= 1 failures= 0 errors= 0
```

**Required changes**

1. Revise the plan’s closure claims, risks, and acceptance criteria; complete plan review and task breakdown before further implementation.
2. Fix B1 and test empty forwarding plus both-flags combinations through the wrapper.
3. Adopt name-based identity, address the identified provider alias, and replace the test that endorses repeated names across endpoints.
4. Close both credential-output paths with regression tests, including an identifier-shaped pasted credential and provider exceptions in text/JSON modes.
5. Replace B3’s fallback-preservation proposal with rejection of unresolved mixed templates; update affected preset-loading tests.
6. Use distinct per-model token counts in the cost test; cover boolean prices and safely reject oversized integers.
7. Document accepted JSON forms and alias platform limits, then run the full suite in a writable test environment and review the resulting fix.

VERDICT: NO-GO

---
delegate: provider=codex model=gpt-6-astra turns=None mode=agent session=None write_dir=None
