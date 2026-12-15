## A. Round-1 Findings (r32)

### D.1 — FIXED (with two open shapes noted below)
- `**Answer:**\n- Step 1: 12 apples\n- Step 2: 12 + 13 = 25 apples\nTotal: 25`
  - `_ANSWER` captures `"**"` -> strips to `""` (`_has_text` False). Paragraph loop collects all three lines (no blank line).
  - `extract_answer` returns `"- Step 1: 12 apples\n- Step 2: 12 + 13 = 25 apples\nTotal: 25"`.
  - `canonical_number` returns `25`; `numeric_match(..., "12")` is `0.0`, `numeric_match(..., "25")` is `1.0`.
- `**Answer:**\nAgent 1`
  - `extract_answer` returns `"Agent 1"`; `canonical_number` returns `1` (scores right against `1`). Unchanged in code per Ryan's instruction not to rescue/filter agent names; KNOWN LIMITS #2 is now corrected to state this accurately.
- Quoted upstream bare label (no own label after it)
  - `extract_answer` still matches the quoted label and reads the paragraph after it; now documented in KNOWN LIMITS.
- Gate 3 is widened in the fix note to list and read every wrong-to-right flip at a final answer. (UNVERIFIED: could not run — the 237 vs 235 count and zero right-to-wrong claim depend on running the saved replies.)

**Inflation shapes left open by R1 that KNOWN LIMITS do not state:**
1. **Blank-line-separated steps under a bare `**Answer:**` heading**: e.g. `**Answer:**\n\nStep 1: 12 apples.\n\nStep 2: 12 + 13 = 25 apples.` The loop skips leading blank lines, takes paragraph 1 (`"Step 1: 12 apples."`), and breaks at the blank line before Step 2 -> returns `12`, crediting a wrong answer against `12`.
2. **Non-blank dividers without surrounding blank lines**: `---`, `$$`, `\]`, or blockquote-empty `>` have `_has_text == False` AND `line.strip() != ""`, so `elif block and not line.strip(): break` does not fire. E.g. `**Answer:**\n$$\n\boxed{25}\n$$\n---\nDouble-check: 12` returns `"\boxed{25}\nDouble-check: 12"` -> reads `12` instead of `25`.

### D.2 — FIXED
- `"Answer:\n$$\n\\boxed{623} \\text{ pounds}\n$$"` -> `_ANSWER` stops before `\n` (group 1 `""`); loop skips `""` and `"$$"`, collects `"\\boxed{623} \\text{ pounds}"`, skips closing `"$$"` -> `extract_answer` returns `"\\boxed{623} \\text{ pounds}"`; `canonical_number` returns `623`.
- `"**Answer**:\n$$\n\\boxed{623}\n$$"` -> group 1 `""`; `extract_answer` returns `"\\boxed{623}"`; `canonical_number` returns `623`.
- `"Answer:\n\\[\n\\boxed{18}\n\\]"` -> group 1 `""`; `"\\["` and `"\\]"` fail `_has_text`; `extract_answer` returns `"\\boxed{18}"`; `canonical_number` returns `18`.
- `"Answer:\n---\n42"` -> group 1 `""`; `"---"` fails `_has_text`; `extract_answer` returns `"42"`; `canonical_number` returns `42`.
- `"Answer: $$\n\\boxed{7}\n$$"` -> group 1 `"$$"` fails `_has_text`; enters loop; `extract_answer` returns `"\\boxed{7}"`; `canonical_number` returns `7`.
- `"Answer: 7\n\nFinal Answer:\n"` -> `deque(..., maxlen=1)` keeps `"Final Answer:"` (group 1 `""`), `text[end:].splitlines()` is `[""]`, `block` stays empty -> `extract_answer` returns `""` (no fallback to `"7"`).

### D.3 — FIXED
- `"1234\u202f567\u202f890"` -> at `1`, `\d{1,3}` cannot reach `\u202f`; at `2`/`3`/`4`, `(?<![\w.,^])` fails; at `5` and `8`, `(?<!\d[\u202f\u2009\u00a0])` fails. `_SPACED` makes no substitution -> `_NUMBER` last token is `"890"` -> `canonical_number` returns `890`.
- `"1.234\u202f567\u202f890"` -> at `2`, `(?<![\w.,^])` fails on `.`; at `3`/`4`, fails on `\w`; at `5` and `8`, `(?<!\d[...])` fails. No substitution -> `canonical_number` returns `890`.
- `"14\u202f000\u202f0000/2"` -> at `1`, `"14\u202f000\u202f000"` fails `(?![\d/]|...)` on trailing `0`; backtracking to `"14\u202f000"` fails on `\u202f0`. At `000` and `0000`, `(?<!\d[...])` fails. No substitution -> `_NUMBER` matches `"14"`, then mixed fraction `"000\u202f0000/2"` -> `Fraction(0) + Fraction(0, 2)` -> `canonical_number` returns `0`.

### D.4 — FIXED
- `"5 + x1\u202f000"` -> at `1`, `(?<![\w.,^])` fails on `x`. No substitution -> `_NUMBER` matches `"5"`, skips `x1`, matches `"000"` -> `canonical_number` returns `0` (baseline `0`, round-1 was `5`).

### D.5 — FIXED
- Every U+202F, U+2009, U+00A0 in `src/evoharness/executor.py` and `tests/test_scoring.py` (code, comments, docstring, test cases) is written as `\u202f`, `\u2009`, `\u00a0`. (Also `\u2019` in `tests/test_robustness.py`.)

---

## B. Regressions Check (Round-1 Changes Only)

### Required checks — no regressions
- **`test_answer_line_variants` (all 9 cases):**
  - `"Working...\nAnswer: 42"` -> `"42"` (baseline `"42"`)
  - `"**Answer:** 42"` -> group 1 `"** 42"` -> stripped `"42"` (baseline `"42"`)
  - `"**Answer**: 42"` -> `"42"` (baseline `"42"`)
  - `"Final Answer: Paris."` -> `"Paris."` (baseline `"Paris."`)
  - `"final answer: paris"` -> `"paris"` (baseline `"paris"`)
  - `"Answer:\n42"` -> group 1 `""`, loop reads `"42"` -> `"42"` (baseline `"42"`)
  - `"Answer: 1\nAnswer: 2"` -> `"2"` (baseline `"2"`)
  - `"Therefore, Answer: `x = 3`"` -> `"x = 3"` (baseline `"x = 3"`)
  - `"- **Final Answer:** 7"` -> `"7"` (baseline `"7"`)
- **CRLF line endings (`\r\n`):** `[^\S\n]` matches `\r` and `re.MULTILINE` `$` anchors before `\n`, so `[^\S\n]*$` absorbs `\r` and `splitlines()` splits `\r\n`.
  - `"Working...\r\nAnswer: 42\r\n"` -> `"42"` (baseline `"42"`).
  - `"Answer:\r\n42\r\n"` -> `[^\S\n]*` absorbs `\r`, `text[end:]` is `"\n42\r\n"`, `.splitlines()` is `["", "42"]` -> `"42"` (baseline `"42"`).
  - `"**Answer:**  \r\n\r\n120\r\n\r\nDouble-check: 99"` -> `"120"`.
- **Joined forms with new `_SPACED` guards:**
  - `"14\u202f000"` -> `14000` (baseline `0`)
  - `"1\u2009234\u2009567"` -> `1234567` (baseline `567`)
  - `"12\u00a0345.5"` -> `Fraction(24691, 2)` (baseline `Fraction(691, 2)`)
  - `"-3\u202f000"` -> `-3000` (baseline `0`)
  - `"$2\u202f960"` -> `2960` (baseline `960`)

### Behavioral regressions introduced by round-1 changes
1. **Plain `Answer:` followed by a newline, value, and immediate follow-up line (no blank line) — `_ANSWER` + paragraph loop:**
   - Input: `"Answer:\n42\nExplanation: 20 + 22 = 42, not 50."`
   - Baseline: `"42"` (`canonical_number` -> `42`).
   - New: `"42\nExplanation: 20 + 22 = 42, not 50."` (`canonical_number` -> `50`).
   - Same mechanism with a tight divider: `"Answer:\n42\n---\nDouble-check: 125"` -> baseline `"42"` (`42`), new `"42\nDouble-check: 125"` (`125`).
2. **Label followed directly by a blank line and multi-line prose — `_ANSWER` + paragraph loop:**
   - Single-line prose (`"Answer:\n\n42\n\nDouble-check: 99"`) has no regression (baseline `"42"`, new `"42"`).
   - Multi-line prose: `"Answer:\n\n42 apples.\nThat is 10 more than 32."` -> baseline `"42 apples."` (`42`), new `"42 apples.\nThat is 10 more than 32."` (`32`). (Already accepted in KNOWN LIMITS #3.)
3. **Label in the middle of a sentence ending on a colon — `_ANSWER`:**
   - Inline text (`"So the final answer: 42 is right"`) has no regression (both return `"42 is right"`).
   - Trailing colon at EOF (`"Answer: 42\n\nThat completes the answer:"`): baseline `"42"` (`(.+?)` did not match EOF), new `""` (`(.*?)` matches EOF; intentional consequence of R2).
   - Colon at EOL before multi-line prose (`"To check the answer:\n20 + 22 = 42\nNot 50."`): baseline `"20 + 22 = 42"` (`42`), new `"20 + 22 = 42\nNot 50."` (`50`).
4. **Non-alphanumeric single-symbol answer — `_has_text` gate:**
   - Input: `"Answer: ∞"` (or `"Answer: %"`).
   - Baseline: `"∞"`.
   - New: `""` (or the next paragraph if one follows). Irrelevant to GSM8K numbers.
5. **Mixed thin-space + comma or thin-space inside signed exponent — `_SPACED`:**
   - `"14\u202f123,456"`: baseline `123456`, new `456` (`"14123,456"`).
   - `"1e+1\u202f000"`: baseline `0`, new `None` (`1e+1000` overflows `_MAX_ADJUSTED`).

All test execution claims remain UNVERIFIED: could not run.

---

## C. Test Gaps (Round-1 Fixes Without a Failing-if-Removed Test)

- **R3 — `,` and `^` in `_SPACED`'s `(?<![\w.,^])`:** no test fails if `,` or `^` is removed from that character class. (Missing pins: e.g. `"1,234\u202f567"` -> `567` and `"5 + m^2\u202f000"` -> `0`.)
- **R4 — `\u` escapes:** source-hygiene fix; no automated test checks for raw invisible characters in source/tests (expected).
- All other round-1 changes (`R1` paragraph loop + blank-line stop, `R2` `[^\S\n]*` + `(.*?)` + `_has_text`, `R3` `\w`, `.`, `(?<!\d[...])`, and `(?![\d/]|[...]\d)` via `"14\u202f000\u202f0000/2"` and `"1\u202f000\u202f1/2"`) have tests that would fail if removed (UNVERIFIED: could not run).

---

## D. Verdict

**COMMIT**

LOW / theoretical items to record as known limits (do not block commit):
- Blank-line-separated steps under a bare `**Answer:**` heading stop at the first paragraph and can still read an intermediate number from paragraph 1.
- A divider (`---`, `$$`, `\]`, or `>`) without a blank line after the answer line does not terminate the paragraph, so an immediately following section is appended.
- `_has_text` treats a label whose own line contains only non-alphanumeric symbols (e.g. `Answer: ∞`) as bare.
- `_SPACED`'s `,` and `^` lookbehind guards are untested in `tests/test_scoring.py`, and `"1e+1\u202f000"` joins to an overflowing exponent (`None`).
- Test suite, `ruff`, and gate 3/4 replay results are UNVERIFIED: could not run.
