exit 0
(a) Contract gap: [tests/test_ollama.py:67](/tmp/claude-1000/t20/test_ollama.py:67) — C2’s three opt-in `EVOHARNESS_OLLAMA` tests are absent. Judge reassignment and accepted 127 seconds are accounted for.

(b) Unrequested work: none material.

(c) Bugs, severity ordered:

- **HIGH** — [src/evoharness/llm.py:358](/tmp/claude-1000/t20/llm.py:358): LiteLLM converts `<think>outer<think>inner</think>SECRET` into `content="SECRET"` before stripping. Reproduced leakage into fresh responses, cache hits, judge prompts and ReAct’s second request. Validate malformed reasoning before accepting content; add an SDK-path regression. [1.110.2 parser](https://github.com/BerriAI/litellm/blob/v1.110.2/litellm/litellm_core_utils/prompt_templates/reasoning_utils.py).
- **MEDIUM** — [src/evoharness/llm.py:384](/tmp/claude-1000/t20/llm.py:384): Context checks ignore `extra_params["num_ctx"]`. With 512 configured there, 39+473 tokens and `finish_reason="length"` return partial text successfully. Check the effective request context.
- **MEDIUM** — [src/evoharness/llm.py:339](/tmp/claude-1000/t20/llm.py:339): Default `max_tokens=512` masks `extra_params={"max_completion_tokens":40}` during exhaustion classification. Wire limit is 40, but empty reasoning becomes transient `EmptyResponse`, producing three attempts. Normalize output-limit aliases before sending and checking.

Blob-matched files; runtime probes used LiteLLM 1.106.3:

```text
Ran 26 tests in 0.006s — OK
nested: fresh='SECRET', cached='SECRET', judge=True, ReAct=True
context: returned 'partial', usage=512, num_ctx=512
override: EmptyResponse, calls=3, wire=40, checked=512
```

NOT VERIFIED:

- Full commit test suite: complete target checkout unavailable.
- Live rig rerun and runtime tests on LiteLLM 1.110.2; relevant SDK source checked.

VERDICT: FIX FIRSTchecked=512
```

NOT VERIFIED:

- Full commit test suite: complete target checkout unavailable.
- Live rig rerun and runtime tests on LiteLLM 1.110.2; relevant SDK source checked.

VERDICT: FIX FIRST

[exited with code 0]
