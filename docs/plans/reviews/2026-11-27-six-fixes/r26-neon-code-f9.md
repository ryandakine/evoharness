(a) None. Every item in Addendum F9 is implemented as specified: `load_spec` in [cli.py](file:///home/osi/evoharness/src/evoharness/cli.py) counts distinct `mixed._identity` values over `genome.active_nodes()` when `needs_models` is truthy, keeps the error text unchanged, leaves specs without `needs_models` untouched, and [test_cli.py](file:///home/osi/evoharness/tests/test_cli.py) covers duplicate models, `ollama_chat/m` vs `ollama/m` (both cases), disconnected nodes (`edges=[]`), and retains the four distinct connected models test (`test_mixed_template_via_spec_routes_four_different_models`). Each of the three new tests fails on `879c3c4`.

(b) None. Only the comment on `PRESETS["mixed"]` in [cli.py](file:///home/osi/evoharness/src/evoharness/cli.py) was updated to match the new invariant.

(c) None.

UNVERIFIED: could not run

COMMIT
