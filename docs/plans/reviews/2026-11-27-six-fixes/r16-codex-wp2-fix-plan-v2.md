V2 is substantially aligned with Ryan’s request and resolves most objections to v1. It needs changes before implementation, chiefly because **F4’s proposed check still permits four calls on one model**, and its requirement that every F1–F5 test fail on `b32a57e` is incorrect.

I verified branch `plan/benchmark-mixed-committee`, HEAD `b32a57e`, and read all six requested documents, the WP2 contract, implementation, and affected tests, including `tests/test_cli.py`. I changed no files. Reproductions used mocked providers and in-memory substitutions.

**Drift and review coverage**

- **Addressed:** F1 answers r11–r14’s identity objections; F2 closes empty wrapper forwarding; F3 closes identifier-shaped credential echo; F5 addresses overflow; F6 strengthens cost attribution and empty-flag coverage; F7 documents string entries and launcher limitations.
- **Owner alignment:** Three distinct solvers plus a different judge matches Ryan’s November 29 decision. Generic provider examples are a reasonable documented choice; configuring his actual providers remains separate.
- **Reasonable dispositions:** Resolver-level mutual exclusion satisfies the amended contract after F2. Keeping `--mixed`, installer integration, and AGENTS entries is coherent. Declining the minor decoding/home-expansion issues is reasonable, although “does not leak contents” is a security assessment, not a complete usability justification.
- **F4 only partially answers r12/r14:** Rejecting an absent model table fixes the demonstrated unresolved-template case. Counting table entries does not ensure the nodes use those models.
- **Documentation remains incomplete:** “Allowed fields” does not explicitly cover the type/price restrictions or rejection of mixed flags on other presets that r12/r13 asked to document. F7’s pricing sentence also needs correction below.
- **Dropped detail:** r13 identified that explicitly zero-priced spec models override nonzero CLI prices and produce “Cost tracking disabled.” V2 records partial pricing but omits this separate behavior. I reproduced it.
- **Live evidence:** Treating the recorded run as routing evidence, rather than useful-answer evidence, is appropriate. However, the write-up contains no revision/tree identifier establishing v2’s claim that it exercised exactly the code in `b32a57e`. That equivalence remains unverified.
- **Process:** V2 restores plan review before implementation, but should explicitly retain Ryan’s **reviewed plan → task list → build** gate. A completed review alone is not the entire pre-build gate.

The proposed work adds no material unrelated feature.

**F1–F7 assessment**

The baseline outcomes below were exercised with existing tests or equivalent in-memory probes. The proposed tests themselves have not been written.

| Fix | Change and “could break” assessment | Would its proposed tests fail on `b32a57e`? |
|---|---|---|
| **F1** | Correct. Name-only identity and the Ollama prefix equivalence address the reviewed bypasses. Risks should also mention direct Python callers losing the `default_api_base` keyword, and configurations newly rejected because of the prefix equivalence. Keep this normalization confined to identity checking. | **New rejection cases: yes.** Same-name solver and judge entries across endpoints, and both Ollama-prefix positions, were accepted. **Retained name-case cases: no**—they already reject duplicates. |
| **F2** | Correct. Risks extend beyond the example: empty `--models-file`, both flags with either empty, and empty mixed flags on other presets change from silent omission to errors. These are intended compatibility changes. | **Yes for all four forwarding cases.** I exercised `Wrapper.command_for`; each empty argument was dropped, including both-flags combinations. |
| **F3** | Correct and appropriately scoped. The two existing tests named in F3 really do assert the variable name and need updating. Retain checks for entry/field identification, exit 2, and zero provider calls. | **Yes for the new non-echo assertion.** The synthetic identifier appeared in the current error. Existing successful credential-resolution assertions should continue passing. |
| **F4** | **Incomplete.** `load_spec` defaults integer nodes to model index 0. Supplying four table entries leaves `[0, 0, 0, 0]`. Specify how the mixed template receives or requires distinct node assignments. Special-case `SpecLoading.test_presets_are_valid_specs` with explicit assertions rather than merely skipping mixed. | **Unresolved-template rejection: yes. Four-model loading: no. Listing/renaming: no.** Both unresolved and table-only specs currently execute four mocked calls on one model. A fully resolved spec executes four different models. |
| **F5** | Correct overflow handling. “Could break: nothing” should say no valid configuration changes; oversized inputs change from uncaught `OverflowError` to the normal validation error. Test both price fields. | **Huge integer: yes. `True` and `False`: no.** Both booleans already raise the expected price error. Removing the boolean guard in memory demonstrated that these are useful regression tests. |
| **F6** | Correct. Use deterministic, model-associated token counts so both JSON and text invocations get predictable usage. “Tests only” is accurate. | **No, correctly acknowledged by F6.** Baseline probes passed. Price rotation, a truthiness check for the CLI file flag, and resolver fall-through mutations each broke the corresponding strengthened assertion. |
| **F7** | Appropriate documentation scope, with corrections needed. Missing per-entry prices inherit CLI defaults; they become zero only when those defaults are zero. Explain this, finite/nonnegative/nonboolean price rules, field types, and flag restrictions. The installed console-command fallback and explicit Windows limitation are appropriate. | No executable test is named; none is necessary solely for these documentation edits. |

The concrete F4 reproduction was:

```text
                          table size   node model indices   distinct models called
unresolved mixed template      1       [0, 0, 0, 0]                  1
mixed + four-entry table       4       [0, 0, 0, 0]                  1
mixed + explicit assignments   4       [0, 1, 2, 3]                  4
```

I also simulated the proposed table-length guard in memory: it still accepted the second row. The positive test must establish actual assignments/routing, not merely successful loading.

Documenting partial pricing is an acceptable scoped disposition, but it leaves the report ambiguity unresolved. “Changing every preset is outside this fix” is not a technical necessity; a scoped warning is possible. Record this as a retained limitation, not a corrected report.

**Taskmaster 19**

**The separate-task gate is acceptable for proceeding with this fix plan.** It is not closure of the credential finding or permission to merge.

I reproduced the synthetic provider-error marker appearing in **stderr in both text and `--json` modes**. It did not appear in JSON stdout. Task 19 remains pending, with empty details and test strategy.

“Done” should mean its own reviewed plan, implementation, credential-output regression tests, and fix review. Preserve both gates: no real-key runs and no merge to main beforehand. Local execution must actually be key-free; the CLI loads `.env`, and provider configuration can inherit `LLM_API_KEY`.

**Commands run**

```text
$ PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q --capture=sys -p no:cacheprovider
```

Exit 1. Tail:

```text
ERROR tests/test_react.py::test_react_forced_synthesis_on_max_turns - FileNot...
ERROR tests/test_tools.py::test_path_guard_confinement - FileNotFoundError: [...
ERROR tests/test_tools.py::test_file_tools - FileNotFoundError: [Errno 2] No ...
ERROR tests/test_tools.py::test_bash_tool - FileNotFoundError: [Errno 2] No u...
20 failed, 158 passed, 8 errors, 258 subtests passed in 6.48s
```

The filesystem-dependent cases encountered:

```text
FileNotFoundError: [Errno 2] No usable temporary directory found in ['/tmp', '/var/tmp', '/usr/tmp', '/home/osi/evoharness']
```

These are environment-blocked results, not evidence of implementation regressions.

```text
$ .venv/bin/ruff check . --no-cache
All checks passed!
```

Exit 0. The focused validation/wrapper/spec-loading run also exited 0:

```text
19 passed, 34 subtests passed in 0.07s
```

Filesystem-dependent verification in a writable environment, native Windows execution, and an independent live Ollama rerun: **UNVERIFIED: could not run**.

**Required changes**

1. Strengthen F4 to resolve or reject unbound mixed node assignments. Test unresolved rejection, table-only handling, and actual four-model routing through `--spec`; retain explicit mixed coverage in `tests/test_cli.py`.
2. Replace “every F1–F5 test fails” with a per-case acceptance matrix. Separate new failing reproductions from already-passing regression/positive tests; include CLI error status and zero-call assertions where applicable.
3. Complete the compatibility notes and F7 documentation: removed Python keyword, all empty-flag consequences, price defaults and zero overrides, schema restrictions, and mixed-only flag rules. Explicitly retain the partial-cost reporting limitation.
4. State the task-list gate before implementation and define reviewed/tested completion of Task 19 before keyed runs or merge. Qualify the unsupported exact-tree live-run claim, and require a clean full-suite run in a writable test environment before acceptance.

VERDICT: GO WITH CHANGES

---
delegate: provider=codex model=gpt-6-astra turns=None mode=agent session=None write_dir=None
