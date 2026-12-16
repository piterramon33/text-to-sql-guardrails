# About this run

The one fresh run under the current gate: listed assumptions cost −0.025 each, capped at −0.075
(half the original penalty). See [`../gate-tuning-plan.md`](../gate-tuning-plan.md) for how that
was chosen. It was decided in advance that this run would be reported as is, with no further
tuning.

Claude Haiku 5.5, effort `medium` (`T2SQL_USE_REFUSAL_FALLBACK=false`), every question asked
twice. `meta.json` records commit `f4429f8`; the run used the uncommitted gate change committed
together with these results.

Result: 53/55 answerable questions correct.

- `running_total_2024`: the "through 2024" reading explained in the 2026-12-15 Haiku run's note.
  Both attempts asked first (0.53).
- `top_country_revenue`, one of two attempts: Haiku used `or` as a table alias. `or` is a
  reserved word, so the SQL is invalid (Postgres rejects it too). The guardrails refused it at
  parse time and nothing ran. A model error, stopped before the gate.

The gate: every answer that ran on its own was correct (70 of 70). Both wrong answers that
reached the gate stopped first. 37 of 107 correct answers (35%) still asked, down from 59% under
the original penalty on the 2026-12-15 Haiku run.

While reading this run, a counting bug in `evals/report.py` turned up. It counted answers
rejected before the gate as having "run on their own", so the first rendering showed 70/71. The
report now counts them on a separate line, and every report was re-rendered. In the published
runs only that line and a cost decimal changed.
