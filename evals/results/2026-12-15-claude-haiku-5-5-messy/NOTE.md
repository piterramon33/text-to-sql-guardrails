# About this run

Same eval as the Opus 5.5 run next to it, with `T2SQL_ANTHROPIC_MODEL=claude-haiku-5-5` and
`T2SQL_USE_REFUSAL_FALLBACK=false` (Claude Haiku 5.5 has no server-side refusal fallback).
Effort `medium`, as in the Opus run.

`meta.json` records commit `cb5b028`; the run also used Haiku's prices in `evals/report.py`,
committed together with these results.

The one miss, `running_total_2024`, is a wording ambiguity rather than a plain model error:
the question says "by month through 2024", and Haiku read it as a running total from the first
month (January 2023) to December 2024, stating that reading as an assumption. The gold reads
it as the 12 months of 2024. The gold was not changed after seeing this answer, so it is scored
as a miss. Both attempts asked for confirmation first (confidence 0.45).

6 attempts (all first attempts) hit API timeouts or dropped connections and are in
`errors.jsonl`, not in the score.
