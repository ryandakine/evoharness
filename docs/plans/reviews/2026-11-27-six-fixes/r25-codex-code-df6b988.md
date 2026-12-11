(a) No missing or differently implemented F1–F8 items in the requested diff. F4 implements the amended requirement literally: count distinct model indices. The bugs below expose gaps in that requirement. Full-suite verification remains unavailable.

(b) No unrequested work within `src`, `bin`, `tests`, or `README.md`.

(c) Bugs reproduced at HEAD `879c3c4`:

1. **MEDIUM — Duplicate table entries bypass F4.** [cli.py:157](/home/osi/evoharness/src/evoharness/cli.py:157) counts indices instead of model identities. Failing input: a copy of `PRESETS["mixed"]` supplied through `--spec`, with `models=["ollama/m"]*4` and nodes assigned indices `0,1,2,3`. It exits 0 and makes four calls to the same model. A judge named `ollama_chat/m` also passes alongside solver `ollama/m`.
   
   **Fix:** Amend F4 to count assigned models using F1’s normalized name identity, then implement and test that check.

2. **MEDIUM — Disconnected nodes satisfy `needs_models`.** The same check counts nodes the executor prunes. Failing input: the mixed template with four distinct models, nodes assigned `0,1,2,3`, and `edges=[]`. Despite `needs_models=4`, it exits 0 and calls only the judge.
   
   **Fix:** Amend F4 to count model identities only among `genome.active_nodes()`, then implement and test that check.

Both probes used in-memory JSON file reads and mocked provider responses; the CLI, validation, and executor ran unchanged.

Requested test command, with bytecode writing disabled:

```text
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q
```

**UNVERIFIED: could not run** the full suite. It exited 1 before collection because temporary files were unavailable. Output, traceback tail:

```text
FileNotFoundError: [Errno 2] No usable temporary directory found in ['/tmp', '/var/tmp', '/usr/tmp', '/home/osi/evoharness']
```

Tests that require no temporary files:

```text
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q -s -p no:cacheprovider tests/test_mixed.py::Validation tests/test_mixed.py::Wrapper tests/test_cli.py::SpecLoading
uuu....uuuu.uu....uu....uu...uuuuuuuuu.uuu.........uuuuuuuu.............uuuuuu.
40 passed, 39 subtests passed in 0.05s
```

```text
.venv/bin/ruff check --no-cache .
All checks passed!
```

Probe output:

```text
mixed template, duplicate model table: exit=0, calls=4, models=['ollama/m', 'ollama/m', 'ollama/m', 'ollama/m']
mixed template, judge alias: exit=0, calls=4, models=['ollama/m', 'ollama/b', 'ollama/c', 'ollama_chat/m']
needs_models=4, disconnected solvers: exit=0, calls=1, models=['ollama/d']
mixed preset, duplicate model list: exit=2, calls=0, models=[]
evoharness: error: bad swarm spec: the mixed preset needs three different solver models
mixed preset, four distinct models: exit=0, calls=4, models=['ollama/a', 'ollama/b', 'ollama/c', 'ollama/d']
```

FIX FIRST

