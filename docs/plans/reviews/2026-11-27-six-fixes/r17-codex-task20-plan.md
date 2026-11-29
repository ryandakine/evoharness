**The plan is not ready to unblock the benchmark.** C1 is useful defensive cleanup, but C2 does not deliver the promised context enforcement, and C3 leaves model selection, feasibility, and measurement unresolved.

I confirmed HEAD is `b32a57e97c85804250868ab28a70f372239a4524`. I changed no files. The plan exists as an untracked file; the working-tree status was unchanged afterward.

**Drift from the task and write-up**

| Item | Assessment |
|---|---|
| Strip thinking before forwarding outputs | C1 addresses tagged text in fresh API responses. It does not address untagged rambling or previously cached responses. |
| Set and enforce context size | C2 weakens this to an optional setting plus an admitted heuristic. With the flag omitted—or an underestimate—silent truncation remains possible. |
| Decide benchmark feasibility | C3 schedules a development measurement but supplies no completed feasibility decision. |
| Write-up’s concern about mixed-arm model quality | Unresolved. “One small non-thinking model for most arms” does not specify replacements or acceptance criteria for E. |
| Owner’s latest constraints | Free local execution, Colibri stopped, and a small non-thinking base model are consistent with the supplied approval. WP1 itself still specifies `qwen3:8b` and its old fallback rule. |
| Added scope | Unclosed/case-insensitive tag handling, CLI forwarding, and cache configuration are reasonable implementation details. The output-token reservation is an additional policy that needs precise semantics. |
| Deferred work | General raw-response logging and reply shortening can remain separate. However, some diagnostic evidence and an explicit overflow/failure policy are necessary before trusting benchmark results. |

Task 20 is a reasonable prerequisite to Ryan’s requested benchmark, despite being raised by the previous session. That does not justify presenting unresolved hypotheses as established diagnoses.

“**Cause 1 is not what the write-up said**” overstates the evidence. The code confirms that a separate `reasoning_content` field is ignored. Two short probes of one model establish only how those particular responses were represented. They do not establish how the earlier 4,096-output-token response was represented or whether it contained tags. The write-up already explicitly asked to strip inline tags.

A defensible replacement is: “Separate reasoning fields are already excluded; inline thinking remains possible. The original response’s representation is unknown, so stripping tags is not a demonstrated fix for that incident.”

Similarly, the reported truncation probe supports the existence of truncation under those conditions; it does not prove that truncation caused the original judge’s wrong answer.

**All rig measurements: UNVERIFIED: could not run.** This includes Ollama version, reasoning-field placement, token counts, effective context sizes, both-route passthrough, GPU residency, three-second latency, and the proposed live verification.

**C1: right defensive fix, incomplete failure analysis**

[APIBackend._once](/home/osi/evoharness/src/evoharness/llm.py:236) reads `content`, retains inline tags, and ignores the separate reasoning field. I reproduced that behavior with mocked completions and confirmed that inline thinking reaches a second graph node.

The proposed fix needs these qualifications:

- Removing inline text cannot repair an untagged invented answer.
- Literal tags in examples or code can destroy legitimate content. Define behavior for malformed, nested, and closing-only tags.
- The example requires trimming the newline after a removed block, while untagged replies must remain byte-identical. Specify conditional whitespace handling.
- “Spent its output on thinking” is only justified when there is evidence of thinking. An ordinary empty response should retain an accurate generic explanation.
- Tool-call-only responses must remain valid. Preserve usage and tool arguments.
- The retry mechanism is unchanged, but its **application changes**: an inline thinking-only response that currently succeeds will become an error and may consume three attempts.
- Old cache entries bypass `_once` entirely. Merely documenting this leaves the downstream-cleanliness guarantee false for reused caches.

**C2: context selection is useful; character counting is not enforcement**

The estimate has both false accepts and false refusals:

| Case | Consequence |
|---|---|
| Token-dense text: punctuation, identifiers, some numeric strings, Unicode, or other languages | Character count can underestimate tokens. This is not restricted to non-English input. |
| Chat templates, special tokens, model-supplied system text | Tokens can exist outside the counted message contents. |
| Tool schemas and assistant tool-call arguments | They contribute to the request but are omitted by the proposed formula. |
| Structured message contents | Counting list elements or string representations would not count the actual rendered input. |
| `max_tokens=None` treated as zero | An unknown/default generation allowance becomes a fictitious zero-token allowance. |
| Generation overrides in `extra_params` | Checking the constructor value can reserve a different amount from the actual request. |
| Compressible prose or repetition | The estimate can reject a prompt that fits comfortably. |

For illustration, 6,000 characters that tokenize to 6,000 tokens would pass a 4,096-token limit with a 512-token reserve: the estimate is only 2,512. Conversely, 18,000 characters at the probe’s reported 5.4 characters/token are about 3,334 tokens; with a 512-token reserve they could fit, while the estimate rejects them at 6,512.

These are arithmetic counterexamples, not measurements of the rig’s tokenizer. A pessimistic average is not an upper bound.

There is a stronger mechanism to investigate: **Ollama v0.32.5 exposes top-level `truncate` controls for both chat and generate requests**, and its server source uses them to control truncation. `shift` separately controls context shifting during generation. This is source evidence; operation on this rig remains **UNVERIFIED: could not run**. [Request types](https://github.com/ollama/ollama/blob/v0.32.5/api/types.go), [server handling](https://github.com/ollama/ollama/blob/v0.32.5/server/routes.go).

Do not assume that adding `truncate=False` to LiteLLM kwargs is sufficient. Installed LiteLLM is **1.110.2**. I executed its extracted chat transformation method with helper stubs; it produced:

```python
{
    "options": {"truncate": False, "num_ctx": 1024},
    # no top-level truncate
}
```

That isolated result is not an end-to-end SDK test. Full LiteLLM import was blocked by the temporary-directory restriction. Nevertheless, it identifies exactly why wire-payload tests are required.

LiteLLM also provides `token_counter` and custom tokenizers. That is better than character division when configured with the correct tokenizer, but its documented fallback is tiktoken. Neither an unmatched tokenizer nor counting contents without the actual template provides exact Ollama accounting. [LiteLLM token-counting documentation](https://docs.litellm.ai/docs/completion/token_usage).

Prefer verified server-side rejection as the authoritative safeguard, with accurate token counting for early rejection and output budgeting. Distinguish “no HTTP request” from “server rejects before generation”; these are different guarantees. Normalize deterministic provider overflow errors before the transient-error heuristic.

**Should `--num-ctx` default to unset?** It may remain an unset parser value, but it should not silently select the unsafe behavior described here. Require an explicit value for benchmark runs. For ordinary Ollama use, either require a value or resolve and report a deliberate context policy with truncation disabled. There is no need to jump automatically to 8192; a smaller explicit context with reliable rejection addresses the memory concern.

“Could break” also needs false refusals, unknown output limits, parameter conflicts, cache bypass, and memory/latency changes from larger contexts. Increasing `--max-tokens`, as C1 recommends, can itself cause C2 to reject more requests.

**Named-test audit**

These tests do not exist yet, so the following describes whether their intended behavioral assertions would distinguish HEAD—not an executed red/green result.

| Proposed test | Would distinguish HEAD? |
|---|---|
| Strip one inline block | Yes. |
| Multiple blocks and uppercase tags | Yes. |
| Unclosed thinking-only block raises a thinking-specific error | Yes; HEAD accepts the nonempty tagged text. |
| Untagged reply byte-identical | **No.** I verified that HEAD already passes this behavior. |
| Second node receives no inline thinking | Yes, if the fixture actually contains inline thinking. |
| `num_ctx` forwarded for both Ollama routes | Yes through the proposed new interface; assert its value and eventual wire placement. |
| `num_ctx` absent for `openai/x` | The omission behavior already exists; this is a regression test. |
| Over-limit request makes zero calls/retries | Yes, if it reaches the intended validation rather than failing on a missing constructor argument. |
| Under-limit request succeeds | Ordinary success already works; pair it with assertions about enforcement and forwarding. |
| CLI rejects `0` and `-5` | A weak “exit 2” test already passes because HEAD rejects **all** `--num-ctx` arguments. Also require positive acceptance and a positivity-specific error. |
| Only judge overflows, names agent 3 | Yes for the new overflow path; error attribution itself already exists. Assert solver calls and zero judge calls. |
| Wrapper forwards flag | Yes through the ordinary wrapper path. `bin/swarm run` already forwards arbitrary arguments. |
| C3 | No specific tests are named. |

Replace “every new test fails on b32a57e” with a distinction between behavior-changing tests and regression tests. Add boundary, tool-schema/history, override, cache, reasoning-only/tool-only, and actual HTTP-payload coverage.

**What the benchmark still needs**

C3 is directionally sensible, but three seconds for one small-model call is not comparable to 1,150 seconds for a four-model question. Model size, output length, loading, and GPU residency all changed.

Before test execution:

- **Reconcile WP1 with the owner’s decision.** Freeze the base model and digest, thinking behavior, E’s four models, context/output limits, concurrency, and development selection rule. Do not retain contradictory defaults across documents.
- **Measure whole arms on development data.** Include long answers, judges, model loading/swapping, retries, and failures. Apply the 12-hour fallback before opening test results.
- **Define failure handling.** Context refusals, empty responses, timeouts, and output truncation must not silently remove difficult questions or trigger selective reruns.
- **Preserve reproducibility.** Include context and processing-policy versions in cache identity, alongside generation settings and model digests. Record dependency versions and effective settings. Retain enough per-call evidence to diagnose failures, including finish reasons and raw versus cleaned output.
- **Define costs consistently.** Distinguish logical graph calls, actual provider attempts, nominal cached tokens, and measured execution time.

That last item is already material. My in-memory retry fixture made **two provider attempts**, consuming fixture totals of **20 input / 105 output tokens**, but `run_genome` reported **one call, 10 input / 5 output tokens**. The first empty response’s usage is discarded before a `Response` reaches accounting.

I also tested WP1’s proposed solver preloading against the current [node-cache key](/home/osi/evoharness/src/evoharness/executor.py:449). Three one-node graphs preload node index 0; the committee’s solver indices are 0, 1, and 2. The subsequent committee needed **three new calls**, giving **six total**, rather than only one judge call. A `CachedBackend` strategy or explicit cache remapping could address this, but the runner must demonstrate it.

A fully cached graph reported **zero calls with 40 input / 20 output tokens**. Those are intentional nominal-token semantics, but combining them with cache-hit elapsed time would produce a misleading accuracy–cost table. CLI JSON also currently omits token totals, so a CLI-driven runner needs another reporting path.

Finally, Taskmaster tasks 11 and 20 both currently have empty dependency lists. “20 blocks 11” is prose, not an encoded dependency.

**Verification**

The plan’s claims about reasoning-field exclusion, inline forwarding, cache bypass, retry count, parameter overrides, and executor error attribution were checked against code and exercised with in-memory mocks. CLI handling of `AgentError` returning 1 is present in [cli.py](/home/osi/evoharness/src/evoharness/cli.py:357).

I invoked the requested pytest command with bytecode and pytest cache writes disabled:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTEST_ADDOPTS='-p no:cacheprovider' \
  .venv/bin/python -m pytest -q
```

It exited 1 before collection. Tail:

```text
  File "/home/osi/.local/share/uv/python/cpython-3.12.14-linux-x86_64-gnu/lib/python3.12/tempfile.py", line 308, in _gettempdir
    tempdir = _get_default_tempdir()
              ^^^^^^^^^^^^^^^^^^^^^^
  File "/home/osi/.local/share/uv/python/cpython-3.12.14-linux-x86_64-gnu/lib/python3.12/tempfile.py", line 223, in _get_default_tempdir
    raise FileNotFoundError(_errno.ENOENT,
FileNotFoundError: [Errno 2] No usable temporary directory found in ['/tmp', '/var/tmp', '/usr/tmp', '/home/osi/evoharness']
```

Full suite: **UNVERIFIED: could not run** in this read-only environment. This is an environment failure, not evidence of failing repository tests.

`.venv/bin/ruff check --no-cache .` returned:

```text
All checks passed!
```

Required changes:

1. Correct the causal claims; separate observed adapter behavior, reported probes, and the unresolved original incident.
2. Replace heuristic-only enforcement with verified overflow rejection. Specify output reservation, effective parameter precedence, and safe unset behavior.
3. Complete C1’s whitespace, malformed-tag, tool-call, retry, and cache-invalidation contract.
4. Rewrite the test matrix to distinguish regression tests from genuinely new behavior; require wire-payload and live overflow verification.
5. Reconcile WP1/C3, freeze models/settings on development data, and establish whole-arm feasibility before test execution.
6. Define failure and cost accounting, including retries, cached timing, and solver preloading; add the Taskmaster dependency and obtain a completed pytest run.

VERDICT: NO-GO

---
delegate: provider=codex model=gpt-6-astra turns=None mode=agent session=None write_dir=None
