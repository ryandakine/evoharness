### A. Plan items missing or done differently

- **S1 (judge role in `src/evoharness/cli.py`):** **Built as written.** `JUDGE` matches the plan's wording character-for-character, is shared by `committee` and `mixed`, `audit` is untouched, and no answer-rescue code was added.
- **S1 tests (`tests/test_cli.py`):** **Built as written.** Checks role equality between `committee` and `mixed`, plus the task-answer and no-agent-name clauses (and the `Finish with 'Answer: <final answer>'` clause).
- **S2 (`extract_answer` in `src/evoharness/executor.py`):** **Built differently in effect.** The new scan works for wrapper-closed bare labels (`**Answer:**`), but because `_ANSWER` was kept with `\s*` (which crosses `\n`) before `(.+?)`, plain `Answer:` and `**Answer**:` before a lone `$$`, `\[`, or `---` line capture that markup token as a non-empty `answer` and never enter the new scan; a trailing plain `Final Answer:\n` does not match `_ANSWER` at all and falls back to an earlier label (see D.2).
- **S2 tests (`tests/test_robustness.py`):** **Built as written.** Covers the two prose replies, `$$`-fenced and `\[`-fenced boxed replies, nothing-after-label, and markup-only-after-label (plus two extra cases: blank line then bold, backtick-space wrapper). All bare-label fence/no-fallback cases use `**...**` after the colon, so the plain-label gap is untested.
- **S3 (`canonical_number` in `src/evoharness/executor.py`):** **Built differently at multi-group boundaries.** `_NUMBER` is untouched and the three separator codepoints match the plan, but `_SPACED`'s lookbehind (`(?<![\d.,])`) and lookahead (`(?![\d/])`) still allow matches to start inside a longer number or decimal when two or more 3-digit groups follow an invalid prefix, and allow backtracking to join a prefix before a 4-digit tail (see D.3).
- **S3 tests (`tests/test_scoring.py`):** **Built as written.** Covers real strings, all three space characters, sign, `$`, decimal tail, `numeric_key` equivalence with `14,000`, and all listed non-joining cases (plus `"Agent\u00a01"` and `numeric_match("**14\u202f000 bars**", "14000")`).
- **KNOWN LIMITS:**
  1. Plain space (`14 000`) read as two numbers — **accurate.**
  2. *"A judge that names an agent in spite of the instruction is scored wrong."* — **inaccurate.** It is not rescued, but `canonical_number("Agent 1")` returns `1`, so it scores **right (`1.0`)** whenever the task's reference answer is `1` (or `2` for `Agent 2`, `0` for `0`), and S2 extends this to `**Answer:**\nAgent 1`.
  3. First line with text taken after a bare label even if answer is on a later line — **accurate for `**Answer:**`; inaccurate for plain `Answer:` / `**Answer**:` before `$$`/`\[`/`---`.**
  4. European decimal comma (`14\u202f000,50`) reads as `50` — **accurate.**

---

### B. Work the plan did not ask for

None of substance. The diff touches only the five files named in the plan and adds only minor extra test cases (`"**Answer:**\n\n**42**"`, `"Answer: `  `\n\nParis"`, `"**Answer:**"`, `"Agent\u00a01"`, `"Finish with 'Answer: <final answer>'"`) and docstrings/comments directly supporting S1–S3.

---

### C. Drift from the owner's request

No dropped items or unauthorized features; Ryan's `"For all the questions, just do your recommendation"` covers S1–S3 and the delegated choices. One subtle drift to flag:

- **S1 changes the judge's task, not just its output format.** The old prompt (`"Compare the supplied solutions, weigh their reasoning, and decide"`) and `PRESETS["committee"]["description"]` (`"judge who picks the best-supported answer"`) frame the judge as a selector; `JUDGE` changes `"decide"` to `"work out the answer to the task"`, nudging the judge to re-solve the problem itself. The plan partially accounts for this by restarting development calibration after the commit, but it goes slightly beyond fixing `"Answer: Agent 1"` formatting and leaves `committee`'s description out of sync with its role.

---

### D. Bugs

#### 1. [HIGH] S2 can turn WRONG answers into RIGHT scores on bare `**Answer:**` replies (D.1, D.3, D.5) — and Verification Gate #3 does not check for it

Taking the first line with any alphanumeric character after `**Answer:**` inflates wrong answers into right scores in three distinct shapes, where the old blank result honestly scored `0.0`:

- **Input A (multi-line breakdown ending in a wrong total):**
  `text = "**Answer:**\n- Step 1: 12 apples\n- Step 2: 12 + 13 = 25 apples\nTotal: 25"`, `reference = "12"`
  - Trace (old): `_ANSWER.findall(text)` -> `["**"]` -> `""` -> `canonical_number("")` is `None` -> `0.0`.
  - Trace (new): `labels[0]` matches `"Answer:**"` (`group(1) == "**"`, `end() == 11`). `answer` strips to `""`. `text[11:].splitlines()` yields `""`, `"- Step 1: 12 apples"`, ... First alnum line is `"- Step 1: 12 apples"`. `canonical_number("- Step 1: 12 apples")` -> `12` -> `numeric_match` returns **`1.0`**, awarding a right score to a model that concluded `25`.
- **Input B (judge disobeying S1 with a bare label when reference is `1` — also contradicts KNOWN LIMITS #2):**
  `text = "**Answer:**\nAgent 1"`, `reference = "1"`
  - Trace (old): `extract_answer` -> `""` -> `0.0`.
  - Trace (new): `labels[0][1]` = `"**"` -> `answer = ""` -> next alnum line is `"Agent 1"` -> `canonical_number("Agent 1")` -> `1` -> `numeric_match` returns **`1.0`**.
- **Input C (multi-agent arm quoting an upstream agent's `**Answer:**` and omitting its own `Answer:` label — D.3 arm asymmetry):**
  `text = "Agent 0 concluded **Answer:**\n120\nThat is wrong; the true total is 150."`, `reference = "120"`
  - Trace (old): `_ANSWER` matches `"Answer:**"` -> `""` -> `0.0`.
  - Trace (new): `labels[0][1]` = `"**"` -> `answer = ""` -> next alnum line is `"120"` -> `numeric_match` returns **`1.0`**, crediting a final agent whose answer was `150`. This cannot happen in `solo`.

Verification Gate #3 only gates *"no reply goes from right to wrong"* and does not audit `wrong -> right` flips on the saved replies to confirm none are inflated wrong answers.

#### 2. [MEDIUM] S2 fails on plain `Answer:` and `**Answer**:` bare labels before `$$`, `\[`, or `---`, and falls back to an earlier label on trailing `Final Answer:\n`

Because `_ANSWER = re.compile(r"(?im)\b(?:final\s+)?answer\s*[*_`]*\s*[:：]\s*(.+?)\s*$")` uses `\s*` (which matches `\n`) followed by `(.+?)`, the new line-skipping scan only runs when wrapper characters follow `:` on the same line (like `**Answer:**`).

- **Input A (plain `Answer:` or `**Answer**:` before display math or rule):**
  `text = "Answer:\n$$\n\\boxed{623} \\text{ pounds}\n$$"`, `reference = "623"`
  - Trace: `\b(?:final\s+)?answer` matches `"Answer"`, `[:：]` matches `":"`, `\s*` consumes `"\n"`, `(.+?)` captures `"$$"`, `\s*$` matches end of line 2. `labels[0][1]` is `"$$"`. `"$$".strip(" \t*_`\"'").strip()` is `"$$"` (truthy), so `if answer: return answer` returns **`"$$"`** -> `numeric_match` returns **`0.0`**.
  - Same trace fails on:
    - `"**Answer**:\n$$\n\\boxed{623}\n$$"` (`\s*[*_`]*\s*` consumes `"**"`, `[:：]` consumes `":"`, `\s*` consumes `"\n"`, returns **`"$$"`**).
    - `"Answer:\n\\[\n\\boxed{18}\n\\]"` (returns **`"\\["`**).
    - `"Answer:\n---\n42"` (returns **`"---"`**).
    - `"Answer:\n\n---\n$$"` (returns **`"---"`** instead of `""`).
- **Input B (trailing bare label without `**` falls back to earlier label, contradicting S2's contract):**
  `text = "Answer: 7\n\nFinal Answer:\n"`
  - Trace: Match 1 is `"Answer: 7"` (`group(1) == "7"`). At `"Final Answer:\n"`, `[:：]` matches `":"`; `\s*` consumes `"\n"` and hits EOF so `(.+?)` fails; backtracking `\s*` to `""` still fails because `.` does not match `"\n"`. No second match is produced, so `labels[0]` is Match 1 and `extract_answer` returns **`"7"`** instead of `""`.

Fix: restrict post-colon space in `_ANSWER` to horizontal whitespace `[ \t]*` with `(.*?)` (i.e. `r"(?im)\b(?:final\s+)?answer\s*[*_`]*\s*[:：][ \t]*(.*?)[ \t]*$"`), and gate the same-line return on `any(ch.isalnum() for ch in answer)`.

#### 3. [MEDIUM] `_SPACED` starts inside longer/decimal/comma numbers when 2+ trailing 3-digit groups exist, and backtracks to partially join before a 4-digit tail (D.2, D.4)

`_SPACED = re.compile(rf"(?<![\d.,])\d{{1,3}}(?:[{_GROUP_SPACES}]\d{{3}})+(?![\d/])")`

- **Input A (starts inside a longer number or SI-spaced decimal — D.2 & D.4):**
  `text = "1234\u202f567\u202f890"` (and `text = "1.234\u202f567\u202f890"`, `text = "1,234\u202f567\u202f890"`)
  - Trace on `"1234\u202f567\u202f890"`: index 0 (`1`) fails (`1234` is 4 digits); indices 1–3 (`2`,`3`,`4`) fail `(?<![\d.,])`; index 5 (`5`) is preceded by `\u202f` (not in `[\d.,]`), so lookbehind **succeeds**, `\d{1,3}` matches `"567"`, `(?:...)+` matches `"\u202f890"`, lookahead succeeds at EOF. `_SPACED.sub` produces `"1234\u202f567890"`. `_NUMBER` returns **`567890`** (old code returned `890`).
  - Trace on `"1.234\u202f567\u202f890"`: index 2 (`2`) fails lookbehind (`.`), index 6 (`5`) passes lookbehind (`\u202f`), `_SPACED.sub` produces `"1.234\u202f567890"`, `_NUMBER` returns **`567890`** (old code returned `890`).
- **Input B (backtracks past a 4-digit tail group to join the prefix — D.4):**
  `text = "14\u202f000\u202f0000/2"` (and `text = "14\u202f000\u202f0000"`)
  - Trace on `"14\u202f000\u202f0000/2"`: at index 0 (`1`), `\d{1,3}` matches `"14"`, `(?:...)+` greedily takes 2 groups `"\u202f000\u202f000"`, next char `'0'` fails `(?![\d/])`. The engine backtracks `(?:...)+` to 1 group (`"14\u202f000"`), where the next char is `'\u202f'`, so `(?![\d/])` **succeeds**. `_SPACED.sub` produces `"14000\u202f0000/2"`. `_NUMBER` parses the mixed fraction `14000 0000/2` and returns **`14000`** (old code matched `14`, then `000 0000/2` -> **`0`**).
- (Checked for catastrophic backtracking: none; `\d` and `_GROUP_SPACES` are disjoint and backtracking terminates in O(1) per position, so `_SPACED` is linear O(N).)

Fix: tighten lookbehind to `(?<![\w.,^])(?<!\d[{_GROUP_SPACES}])` (fixed-width 2 chars, valid in Python `re`, still allows `"is\u00a014\u00a0000"`) and lookahead to `(?![\d/]|[{_GROUP_SPACES}]\d)` (or `(?![\d/]|[{_GROUP_SPACES}]\d{4})` if `"1\u202f000\u202f1/2"` should still join `"1\u202f000"`).

#### 4. [LOW] `_SPACED` lookbehind `(?<![\d.,])` is narrower than `_NUMBER`'s `(?<![\w.^])`: on `"5 + x1\u202f000"` (or `"5 + m^2\u202f000"`), `_SPACED` joins `"1\u202f000"` -> `"5 + x1000"`, causing `_NUMBER` to skip `1000` and return `5` instead of `0`.

#### 5. [LOW] `_GROUP_SPACES = "   "` and `tests/test_scoring.py` embed raw invisible Unicode spaces instead of `\u202f\u2009\u00a0`, which look like plain spaces in diffs/editors and are fragile under whitespace normalization.

---

### E. Tests

*(All execution claims below are **UNVERIFIED: could not run**.)*

- **`test_committee_judges_must_answer_the_task_not_name_an_agent` (`tests/test_cli.py`):**
  - Fails on old code (`"work out the answer to the task"` and `"never the name or number of an agent or solution"` are absent); passes on new code.
  - Would still pass if `audit`'s judge role were accidentally changed, or if `"decide"` were left alongside the new text; does not verify model compliance (expected, covered by Verification #4).
- **`test_answer_label_alone_on_its_line_reads_the_next_line` (`tests/test_robustness.py`):**
  - The 6 positive cases fail on old code (old `extract_answer` returns `""`) and pass on new code; case 3 (`623` followed by `Double-check: ... 125`) properly fails a "take rest of reply" implementation.
  - The 3 blank-return pins (`"Answer: 7\n\n**Final Answer:**\n"`, `"**Answer:**\n\n---\n$$"`, `"**Answer:**"`) **already pass on old code** (as intended regression guards).
  - **Gap:** Because every fenced-math and no-fallback case uses `**Answer:**` / `**Final Answer:**`, the suite passes despite Bug D.2 (`Answer:\n$$\n\boxed{623}\n$$`, `**Answer**:\n$$\n\boxed{623}\n$$`, `Answer: 7\n\nFinal Answer:\n`).
- **`test_thin_space_thousands_groups_are_one_number` (`tests/test_scoring.py`):**
  - Every assertion fails on old code (which reads only the last 3-digit group) and passes on new code.
- **`test_spaces_that_are_not_thousands_groups_stay_separate_numbers` (`tests/test_scoring.py`):**
  - All 7 negative pins **already pass on old code** (as intended boundary guards) and pass on new code.
  - **Gap:** None has >=2 trailing 3-digit groups after an invalid prefix (`1234\u202f567\u202f890`, `1.234\u202f567\u202f890`) or a 4-digit tail after a valid group (`14\u202f000\u202f0000/2`), so the suite passes despite Bug D.3 (and D.4).

---

### F. Verdict

**COMMIT AFTER FIXES:**
1. **D.1 (HIGH):** Audit every `wrong -> right` flip (not only `right -> wrong`) across all saved trial replies under S2 to verify no wrong model answer is inflated to a right score; update KNOWN LIMITS #2 to reflect that `"Agent 1"` still scores right when the reference is `1`.
2. **D.2 (MEDIUM):** Fix `_ANSWER` / `extract_answer` so plain `Answer:` and `**Answer**:` skip lone `$$`/`\[`/`---` lines and trailing bare labels do not fall back to an earlier label, and add tests for those forms.
3. **D.3 (MEDIUM) & D.4 (LOW):** Tighten `_SPACED`'s lookbehind and lookahead so multi-group malformed/decimal/prefixed numbers cannot partially join, and add tests for `1234\u202f567\u202f890`, `1.234\u202f567\u202f890`, and `14\u202f000\u202f0000/2`.
4. **D.5 (LOW):** Replace raw invisible spaces in `_GROUP_SPACES` (and tests) with `\u202f`, `\u2009`, `\u00a0`.
