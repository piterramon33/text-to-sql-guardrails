# Confirmation gate: tuning plan

Written on 2026-12-16, before the tuning run's results were read.

## The problem

Correct answers stop for confirmation too often: 43% on Opus 5.5 and 59% on Haiku 5.5 (effort
`medium`). In every Opus confirmation, the penalty that fired was −0.15 for listed assumptions,
while the prompt already asks the model to lower its own score for ambiguity. So ambiguity looks
counted twice. That idea came from the Opus and Haiku-medium runs, so those runs can't also be
the test of it.

## Candidates

The 0.7 threshold and the prompt stay as they are. Only the assumptions penalty changes:

- **A, as now:** −0.05 per assumption, capped at −0.15.
- **B, halved:** −0.025 per assumption, capped at −0.075.
- **C, dropped:** no assumptions penalty.

The other penalties (unmatched columns, sandbox repairs, zero rows, large plans) stay.

## Data

- **Tuning set:** Haiku 5.5 at effort `low`, every question asked twice
  (`tune-haiku-low`). Cheaper settings should give more wrong answers to catch.
- **Every candidate is replayed offline** on the stored results with `t2sql.confidence.score`.
  The runner confirms gated answers, so every answer is graded and the replay is exact.
- **Checks only, not used to choose:** the stored Opus 5.5 and Haiku-medium runs. A fresh live
  run after the change confirms the code is wired up. It asks the same 66 questions again, so it
  gives new answers, not new questions.

## Decision rule

1. **Safety first.** A candidate fails if, on the tuning set, any question with a wrong answer
   lets that answer run without confirmation when candidate A would have stopped it. Wrong
   answers are counted per question, since repeat attempts are not independent.
2. **Ambiguous questions must still be held.** A candidate fails if any ambiguous question is no
   longer held for confirmation (or declined) in any of the three runs.
3. **Among candidates that pass,** take the one with the fewest confirmations on correct
   answers in the tuning set. On a tie, take the simplest (C before B).

## If the data disagrees

- **If a wrong answer has its own score ≥ 0.70 and only the penalty stops it,** the penalty is
  earning its keep. Consider B, or keep A.
- **If a wrong answer runs on its own under every candidate,** report it. Don't move the
  threshold to catch it.
- **If low effort gives no more wrong answers than medium,** the evidence is still too thin.
  Say so, and change nothing beyond what passes rules 1 and 2 with no failures at all to test
  against.

## Addendum, 2026-12-16: what happened

1. **Tuning run** (`2026-12-16-claude-haiku-5-5-low-tuning`): low effort gave no extra wrong
   answers, only the same `running_total_2024` miss. Rule 3 picked C.
2. **Check run with C live** (`2026-12-16-claude-haiku-5-5-no-penalty-rejected`): a new wrong
   answer, `top3_products_units`, scored exactly 0.70 with 4 assumptions and ran unasked. A and
   B would both have stopped it. That is the first case under "If the data disagrees", so C was
   rejected.
3. **B was adopted:** the cheapest candidate under which no wrong answer runs unasked in any of
   the four runs, with every ambiguous question still held.

So C was chosen on a single wrong question and overturned by the check run. That check run
informed the final choice, so it is not a holdout. One fresh run under B follows. If a wrong
answer runs unasked there, it is reported and the gate is **not** tuned again.
