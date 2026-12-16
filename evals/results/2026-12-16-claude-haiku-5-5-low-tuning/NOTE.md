# About this run

This is the tuning set for the confirmation-gate change. The plan and the decision rule are in
[`../gate-tuning-plan.md`](../gate-tuning-plan.md), written before these results were read.

Claude Haiku 5.5 at effort `low` (`T2SQL_USE_REFUSAL_FALLBACK=false`), every question asked
twice, with the gate as it was then: −0.05 per listed assumption, capped at −0.15. The runner
wrote it to a scratch folder as `tune-haiku-low`, which is why the report header shows that name.

Result: 54/55 answerable questions correct, the same as at effort `medium`. The one miss is again
`running_total_2024`, the "through 2024" reading explained in the Haiku-medium run's note. So
low effort did not give more wrong answers to test the gate on.

Replaying the three candidates on this run (`uv run python -m evals.gate_replay <this folder>`):

| Candidate | Correct answers that asked first | Wrong questions that ran unasked | Ambiguous held |
|---|---|---|---|
| A original (−0.05 each, max −0.15) | 54 / 108 (50%) | 0 / 1 | 5 / 5 |
| B halved | 25 / 108 (23%) | 0 / 1 | 5 / 5 |
| C no penalty | 7 / 108 (6.5%) | 0 / 1 | 5 / 5 |

C was chosen on this run. Without the penalty, the wrong answer and every ambiguous answer scored
0.60 on their own, below the 0.70 threshold. A later check run overturned this choice; see the
addendum in `../gate-tuning-plan.md`. B (half the penalty) was adopted instead.
