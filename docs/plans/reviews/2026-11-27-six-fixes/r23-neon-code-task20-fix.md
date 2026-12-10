UNVERIFIED: could not run.

### (a) Plan items missing or done differently

1. **A7 vs. A2 placement of `num_predict` conflict check** — A7 states output-limit conflicts raise in `APIBackend.__init__`, while A2 scopes `num_predict` as an output limit only on `ollama/` and `ollama_chat/` routes. Because `__init__` does not receive the model, [llm.py](file:///home/osi/evoharness/src/evoharness/llm.py#L308-L311) raises `num_predict` conflicts in `_settings` instead of `__init__` (while `max_tokens`/`max_completion_tokens` conflicts and all A5 validation raise in `__init__`).
2. **F3 fingerprint test for output-limit aliases** — The F3 test list includes a preservation check that fingerprints reflect resolved settings. [test_ollama.py](file:///home/osi/evoharness/tests/test_ollama.py#L248-L259) checks omitted vs. explicit `512` (A8) and `num_ctx` equivalence (F2), but adds no assertion that an `extra_params` output-limit alias (`max_completion_tokens` or `num_predict`) changes the fingerprint relative to default `512` (though `fingerprint()` hashes `_settings()`, so the runtime behavior holds).
3. **A8 sleep injection on pre-existing HTTP tests** — Lines 70–112 of [test_ollama.py](file:///home/osi/evoharness/tests/test_ollama.py) are not in the diff; all new HTTP tests and `test_generation_hitting_the_window_is_typed` inject `sleep=self.sleeps.append`, but pre-existing tests above line 113 cannot be checked from this diff alone.

### (b) Work in the diff the plan did not ask for

None. Every production hunk in [llm.py](file:///home/osi/evoharness/src/evoharness/llm.py) and every test addition across [test_api.py](file:///home/osi/evoharness/tests/test_api.py), [test_ollama.py](file:///home/osi/evoharness/tests/test_ollama.py), and [test_thinking.py](file:///home/osi/evoharness/tests/test_thinking.py) maps directly to F1–F4 and A1–A9.

### (c) Bugs

No HIGH or MEDIUM bugs found.

- **LOW — `num_predict` suppresses the implicit `max_tokens=512` default off Ollama routes**
  - **File:** [llm.py](file:///home/osi/evoharness/src/evoharness/llm.py#L304-L306)
  - **Failing input:** `APIBackend(extra_params={"num_predict": 40}).complete("q", ModelSpec("openai/x", 0, 0))` — suppresses the implicit `max_tokens=512` default on a non-Ollama route while `_output_limit()` ignores `num_predict` there, leaving the non-Ollama call with no default output cap and `_output_limit(params) is None`. (Follows A2 bullet 1 literally, but clashes with A2 bullet 3.)
  - **One-line fix:** Scope `"num_predict"` in the suppression set to Ollama routes: `aliases = {"max_tokens", "max_completion_tokens"} | ({"num_predict"} if model.name.startswith(("ollama/", "ollama_chat/")) else set())`.
  - **Tests that still pass with this present:** `test_num_predict_is_ignored_off_ollama` in [test_thinking.py](file:///home/osi/evoharness/tests/test_thinking.py#L280-L285) (it asserts `assertNotIn("max_tokens", ...)`).

- **LOW — Explicit `None` in `extra_params` splits cache fingerprints from omitted settings**
  - **File:** [llm.py](file:///home/osi/evoharness/src/evoharness/llm.py#L354-L358)
  - **Failing input:** `APIBackend(extra_params={"num_ctx": None}).fingerprint(ModelSpec("ollama_chat/m", 0, 0))` vs. `APIBackend().fingerprint(ModelSpec("ollama_chat/m", 0, 0))` (and `extra_params={"max_tokens": None}` vs. `max_tokens=None`) — produces different hashes for equivalent no-limit requests, causing an unnecessary cache miss.
  - **One-line fix:** Drop `None`-valued `"num_ctx"`/`"max_tokens"`/`"max_completion_tokens"`/`"num_predict"` keys from `settings` in `fingerprint()` before hashing.
  - **Tests that still pass with this present:** `test_equal_num_ctx_sources_share_request_and_fingerprint` in [test_ollama.py](file:///home/osi/evoharness/tests/test_ollama.py#L251-L259) (only pairs `extra_params={"num_ctx": None}` with `model.num_ctx=512`, never with `no_ctx`).

- **LOW — `test_extra_params_num_ctx_is_ignored_off_ollama_chat` lives in `Fingerprint`**
  - **File:** [test_ollama.py](file:///home/osi/evoharness/tests/test_ollama.py#L261-L267)
  - **Failing input:** Not a runtime bug; a completion-classification test is placed under `class Fingerprint` instead of a completion test class, so filtering by `Fingerprint` runs an unrelated test.
  - **One-line fix:** Move `test_extra_params_num_ctx_is_ignored_off_ollama_chat` into `ApiBackendExhaustion` in [test_thinking.py](file:///home/osi/evoharness/tests/test_thinking.py).
  - **Tests that still pass with this present:** All tests pass as-is.

COMMIT
