# About this run

`meta.json` records commit `fbab20b`, but the run used the messy `db/schema.sql` and
`db/seed.sql`, which were not committed yet. They are committed together with these results.
The case file matches: `cases_sha` `4def673f1b51` is the `evals/cases.toml` in that commit.

14 attempts (all first attempts) hit API timeouts and are in `errors.jsonl`, not in the score.
