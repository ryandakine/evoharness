codex exit 0
Offline probes ran against supplied code and installed LiteLLM **1.106.3**. Rig timing, inference and dictation restoration remain **UNVERIFIED**.

1. **P1 — “Always restart” became best-effort recovery.** C4 is deferred to WP1; a `/tmp` marker checked on the next invocation cannot restore dictation after wrapper death without another invocation. Require an independent recovery mechanism, state recorded before stopping, and verified restoration. Benchmark exit code 0 must not hide restoration failure.

2. **P1 — The signal trap is insufficient.** Reproduced: `trap restore EXIT INT TERM HUP` can restore on TERM, continue execution, then restore again on EXIT. Specify signal exit codes, child termination/waiting, and idempotent cleanup. Dry-run “restore called” assertions miss continuing benchmarks and duplicate launches.

3. **P1 — Process restoration does not restore the original state.** Active systemd units are stopped but replaced with manually launched scripts. Stopping units after `pkill` permits respawning. Record ownership and launch method; stop supervisors first; verify termination; restore through the original owner. Tray `pgrep` proves neither Whisper readiness nor working dictation. Account for Ollama still occupying GPU memory when Whisper restarts.

4. **P1 — Colibri requirement was dropped from day mode.** Ryan required Colibri stopped for benchmark runs. “Day touches nothing,” reinforced by a zero-stop test, directly contradicts that. Both modes must ensure Colibri is stopped; only overnight may stop dictation.

5. **P1 — Plain `truncate=False` goes into the wrong location.** The installed LiteLLM probe produced `options.truncate`; Ollama expects top-level `truncate`. The `extra_body={"truncate": False}` variant produced the correct placement. Resolve this now and test the serialized HTTP request, including `options.num_ctx`, rather than just `_params()`. [Ollama request schema](https://github.com/ollama/ollama/blob/v0.32.5/api/types.go).

6. **P1 — The fallback truncation detector is demonstrably false.** Your own example retained 1,026 tokens with context 2,048: `1026 >= 2047` is false. Conversely, near-full legitimate prompts can trigger rejection. Require verified server enforcement; this heuristic cannot cover ignored `truncate`. Also, `shift` separately controls context eviction during generation—clarify the scope of “never trims.” [Ollama request schema](https://github.com/ollama/ollama/blob/v0.32.5/api/types.go).

7. **P1 — Acceptance can pass without running the team.** Require fresh response/node caches and evidence of four actual provider requests. `RunResult.calls == 4` is insufficient: executor counts calls into `CachedBackend`, including hits. Pin temperature, worker count and effective settings. Timing isolated questions at 4096 does not establish committee timing at 8192.

8. **P1 — Overflow verification contradicts configuration precedence.** Per-model `num_ctx:8192` overrides the proposed CLI default `--num-ctx 512`. Even at 512, the sample need not overflow. Use an explicitly oversized fixture with effective context 512; assert `PromptTooLong`, not merely nonzero exit.

9. **P1 — Thinking isolation has an untested boundary.** The proposed fake backend bypasses `APIBackend` stripping; unchanged executor forwards its `SECRET`. Either sanitize at the shared response boundary or exercise the actual API adapter in integration tests. Extraction alone already returns `"3"` from `<think>SECRET</think>Answer: 3`. Cover malformed/orphan delimiters and cached responses.

10. **P1 — Cache identity remains incorrect.** `model.api_base=None` omits the effective backend endpoint; I reproduced identical keys across different backend endpoints. Likewise, key effective context/thinking settings, not unresolved defaults or overrides. Deferring temperature/output-limit keys requires enforced separate cache namespaces; one-time invalidation does not solve subsequent collisions.

11. **P2 — Empty-response handling introduces regressions.** Empty stripped text with valid tool calls must remain valid. An exhausted thinking response is not automatically transient: retrying identical parameters can repeatedly consume the time budget. Inspect termination information before claiming “thinking consumed the output limit.”

12. **P2 — Raw preservation is both added scope and incompletely implemented.** `raw_text=content` excludes separately returned thinking and may already be transformed by LiteLLM. Repricing and ReAct aggregation reconstruct `Response`, dropping new metadata unless updated. `complete_messages` does not persist responses, and failed attempts never reach `_persist`. Defaulting legacy raw text to `""` loses the original during sanitation.

13. **P2 — Separate Ryan’s requirements from implementation choices.** Universal 8192 defaults, raw retention and review gates are additions; service handling was omitted from Done. The 8192 performance claim extrapolates across models and tokenizers from weak measurements. Keep context choices benchmark-specific until measured. Also correct two factual errors: **97.4 seconds is below 120**, and Janet’s ducks is **test #0**, not train #0. [Official test data](https://github.com/openai/grade-school-math/blob/master/grade_school_math/data/test.jsonl).

**VERDICT: NO-GO** is below 120**, and Janet’s ducks is **test #0**, not train #0. [Official test data](https://github.com/openai/grade-school-math/blob/master/grade_school_math/data/test.jsonl).

**VERDICT: NO-GO**

[exited with code 0]
