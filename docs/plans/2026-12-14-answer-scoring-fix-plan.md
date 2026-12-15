# Answer-scoring fix plan — right answers marked wrong

Date: 2026-12-14  
Repository: rig working copy `/home/ryan/evoharness-scoring` (a worktree of `/home/ryan/evoharness-bench`)  
Branch: `plan/benchmark-mixed-committee`  
Baseline: `4c30152` (441 passed, 4 skipped on the rig, 154 s)  
Status: built test-first on 2026-12-14; reviewed twice by Gemini Neon (r32, then r33 as a check of the fixes); the fix note and the round-2 limits near the end win over the text above them.

## Contract and evidence

Source of the three findings: the trial run on the rig of 2026-12-12, recorded in the benchmark plan `2026-12-10-wp1-benchmark-amendment.md` under "Found in the saved answers, outside the runner". The saved replies are in `/home/ryan/bench-diag-out` on the rig (diagnostic, not benchmark evidence).

Ryan's words:

- 2026-12-13, after being asked whether to fix the three problems before the official development runs or measure the product as it stands: "ok wat is next".
- 2026-12-14, to the first question (judge fix: (a) reword the instruction only, recommended, or (b) reword and also look up what the named agent answered) and to the questions still to come: "For all the questions, just do your recommendation."

Decisions taken from the recommendations, on that instruction:

1. Fix all three before the official development runs. The first two lower only the swarm arms, for a reason that has nothing to do with whether swarms beat one model. The 200 test questions have not been run, so fixing on development data does not touch the evidence.
2. Judge: reword the instruction only. A judge that still names an agent is scored wrong; the code does not look up that agent's answer.
3. Bare "Answer:" label: read the next line that has a letter or digit in it. Not the whole rest of the reply (see S2).
4. Thousands groups: join only across a narrow no-break space (U+202F), a thin space (U+2009) or a no-break space (U+00A0). A plain space never joins.

## Numbered fixes

### S1. The judge is told to answer the task

**Seen.** With "Compare the supplied solutions, weigh their reasoning, and decide", the judge ended with "Answer: Agent 1" or "**Answer: 0**" (meaning agent 0). Same-model committee: 14 of 50 final answers named an agent and 2 more were a bare 0. Mixed committee: 4 of 50 named an agent.

**Change.** In `src/evoharness/cli.py`, the judge role of the `committee` and `mixed` presets becomes one shared constant:

> You are the judge. Compare the supplied solutions, weigh their reasoning, and work out the answer to the task. Finish with 'Answer: <final answer>', where the final answer is the answer to the task itself, never the name or number of an agent or solution.

The `audit` preset's judge summarizes a trace and is not changed. No code rescues a reply that still names an agent.

**Test.** `tests/test_cli.py`: both presets carry the same judge role, and it asks for the answer to the task and forbids naming an agent. A wording test cannot show that models obey; that is measured (see Verification).

### S2. A bare "Answer:" label reads the next line with text

**Seen.** `**Answer:**` closed with `**`, the answer on the following line. `_ANSWER` captured the `**`, which strips to blank. Debate arm: 2 of 50 final answers (5 of 50 in the base-fit probe). The plain form `Answer:\n42` already worked.

**Change.** In `extract_answer` (`src/evoharness/executor.py`): when the text captured after the last label is empty once the wrapper characters are stripped, return the next line that contains a letter or digit, stripped the same way. If there is none, return blank. Nothing else about label matching changes: the last label still wins, and there is no fallback to an earlier label.

**Why not everything after the label.** Measured on the 168 saved replies with a bare label: the next line with a letter or digit scores right in 136, the last number of the remaining text in 130, because models often add a "Double-check" section whose last number is something else (250 where the answer is 10). A lone `$$`, `\[` or `---` line is skipped, so `$$` / `\boxed{623}` / `$$` reads 623.

**Tests.** `tests/test_robustness.py`, real replies from the trial run first: two prose forms, the `$$`-fenced and `\[`-fenced boxed forms, then pins for "nothing after the label" and "only markup after the label" (both blank).

### S3. Thousands groups split by a thin or no-break space are one number

**Seen.** `qwen3.5-abliterated:4B` writes 14000 as `14 000` with U+202F. `canonical_number` takes the last number in the text, so it read `000`, which is 0. One or two of 50 wherever that model writes the final answer.

**Change.** In `canonical_number`, before `_NUMBER` runs, groups matching "one to three digits, then one or more (U+202F, U+2009 or U+00A0 followed by exactly three digits)" are joined. The match may not start inside a longer number and may not be followed by a digit or `/`, so `1234 567`, `14 0000` and the mixed fraction `2 100/200` are untouched. `_NUMBER` itself is unchanged, so the size limits and every pinned defect stay as they are.

**Tests.** `tests/test_scoring.py`: the real strings, the three separator characters, sign, `$`, a decimal tail, the vote key agreeing with `14,000`; and a second test pinning what must not join (plain space, two-digit group, four-digit group, long first group, both mixed-fraction forms).

## Verification and completion gates

1. Each new test fails before its fix and passes after (S2 and S3 recorded in the review trail; S1 the same).
2. Full suite and `ruff check src tests benchmarks` on the rig.
3. Old and new answer readers run over every saved trial reply. Gate: no reply goes from right to wrong.
4. Judge wording replayed on the saved committee questions on the local models (diagnostic, temperature 0.7 as in the benchmark): the judge prompts are rebuilt from the saved solver replies with the new role. Gate: no final answer names an agent. Questions the judge had right are replayed as a control and reported, not gated, because a reworded prompt at temperature 0.7 is a new draw.
5. One outside code review of the diff against this plan, before the commit.
6. After the commit, the official development runs start from calibration, because the judge prompt is longer and every committee score changes. The count of final answers that name an agent is reported with those runs.

## KNOWN LIMITS

- A plain space between digit groups (`14 000`) is still read as two numbers.
- A judge that names an agent in spite of the instruction is scored wrong.
- After a bare label, the first line with text is taken even when the answer sits on a later line (a bulleted list ending in the total).
- A European decimal comma after joined groups (`14 000,50`) reads as 50, as before.

## Not in this fix

- The parser defects pinned for Taskmaster 17.
- Raising the 1024-token output limit (the stated limit in the benchmark plan stands).
- Any change to `benchmarks/run.py`.

## Fix note after the code review (2026-12-14) — this wins over the text above

Review: `reviews/2026-11-27-six-fixes/r32-neon-code-answer-scoring.md` (Gemini Neon, COMMIT AFTER FIXES). Each finding was traced against the code before being accepted. Round 1 of two; round 2 is a check that these landed, nothing more.

- **R1 (r32 D.1, HIGH). After a bare label the answer is the paragraph, not the first line.** Taking only the first line can credit a wrong answer: `**Answer:**` / `- Step 1: 12 apples` / `- Step 2: 12 + 13 = 25 apples` / `Total: 25` scored right against 12. S2 becomes: the answer is the block of lines after the label up to the next blank line, lines without a letter or digit skipped; the last number in that block wins, as everywhere else. On the saved replies with a bare label this scores 237 right where the first line scored 235, and no reply does worse. Gate 3 is widened: every reply that goes from wrong to right at a final answer is listed and read, not only counted.
- **R2 (r32 D.2, MEDIUM). A bare label is recognised in every spelling.** `_ANSWER` no longer lets the space after the colon run across a line break, so `Answer:` followed by `$$`, `\[` or `---` on the next line is a bare label too. Text on the label's own line counts as the answer only if it has a letter or digit. A reply that ends on a bare label is blank in every spelling (`Final Answer:` used to fall back to an earlier label, `**Final Answer:**` did not).
- **R3 (r32 D.3 MEDIUM, D.4 LOW). Thousands joining cannot start or stop inside a longer run.** `_SPACED` may not start after a letter, digit, `.`, `,` or `^` (the same guard `_NUMBER` uses, plus the comma), nor after a digit and a group space; it may not end before a group space and a digit. `1234 567 890`, `1.234 567 890`, `14 000 0000/2` and `x1 000` (all with U+202F) read as they did before this plan.
- **R4 (r32 D.5, LOW).** The three space characters are written as `\u` escapes in the source and the tests, not as invisible raw characters.
- **Reviewer note C, kept as built.** The judge wording says "work out the answer to the task", which the reviewer reads as more than a format fix. It is the wording of the recommendation Ryan accepted ("tell the judge to work out the answer to the task itself and never name an agent") and the replay under gate 4 used it.

KNOWN LIMITS, corrected and added:

- Replaces the second limit above: a judge that names an agent is not rescued. "Agent 1" reads as the number 1, so it scores right only when the reference happens to be 1 (true before this plan as well).
- Replaces the third limit above: after a bare label the whole next paragraph is the answer and its last number wins, so a paragraph that ends on a side remark with a number reads that number.
- A reply that quotes another agent's bare label and never writes its own label is read from the quoted label (r32 D.1 input C).

## KNOWN LIMITS from round 2 (r33, verdict COMMIT; no further round)

`reviews/2026-11-27-six-fixes/r33-neon-verify-answer-scoring.md` found all five round-1 findings fixed. It listed these as low or theoretical. On the 1,940 saved trial replies none of them made a reply score worse.

- Steps separated by blank lines under a bare label: the first paragraph is read, so an intermediate number in it can be taken as the answer.
- A divider (`---`, `$$`) with no blank line around it does not end the answer paragraph; a section that follows it directly is read as part of the answer.
- `Answer:` alone on its line, then the value, then more lines with no blank line: the last number of that paragraph is read (before this plan: the value line).
- A reply whose last line is a sentence ending in "answer:" is blank (before this plan: an earlier label was used).
- A label whose own line holds only symbols (`Answer: ∞`) is treated as bare.
- In `_SPACED`, the `,` and `^` guards have no test; `14 123,456` (U+202F, then a comma group) reads 456 and `1e+1 000` reads as no number.
- The reviewer could not run code. The test, linter and replay results in the review trail were run by the builder only.

## Review trail

| Step | Status |
|---|---|
| Owner decision | 2026-12-14: "For all the questions, just do your recommendation." |
| Build (2026-12-14, rig, in the main session) | S2, S3 and S1 each written test-first: 4, 7 and 1 failing checks before the fix, all passing after. |
| Gate 4, judge wording replay (S1), 32 judge calls on the local models, run before the review | Of the 20 final answers that had named an agent or were a bare 0 (16 same-model, 4 mixed): 19 now score right, 1 is a wrong number where none of the three solvers was right, 0 name an agent. Control, 12 answers that were right: 10 still right; 1 now answers in cents (24,500 for $245), 1 picked a different solver's number where one of three solvers was right. Diagnostic, not evidence. |
| Outside code review, round 1 | r32 Gemini Neon, COMMIT AFTER FIXES: one HIGH, two MEDIUM, two LOW. All five accepted after tracing; see the Fix note. |
| Round-1 fixes (R1 to R4) | tests written first: 12 failing checks before, all passing after. |
| Full suite and linter, after round 1 | rig, the working copy's own environment, LiteLLM 1.110.2: 446 passed, 4 skipped; `ruff check src tests benchmarks` clean. |
| Gate 3, old and new reader over all 1,940 saved trial replies | 176 go from wrong to right, 0 from right to wrong. The 12 that are final answers were read one by one: each states the reference answer in words or in a box ("John is missing **$100**", `\boxed{300}`, "14 000 bars"), none is a credited wrong answer. The other 164 are solver replies inside a committee or debate, which are passed on as text and not scored; they were counted, not read. Final answers on the 50 development questions, rescored from the saved replies: `qwen3.5-abliterated:4B` alone 43 to 44, `qwen3:8b` alone 48 to 49, same-model committee 28 to 30, debate 43 to 46, mixed committee 42 to 42, votes unchanged. Diagnostic, not evidence. |
| Outside code review, round 2 (verification only) | r33 Gemini Neon: D.1 to D.5 fixed, verdict COMMIT. Low and theoretical items recorded as known limits above. |
