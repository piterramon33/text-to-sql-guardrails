# Eval report: 2026-12-16-claude-haiku-5-5-halved-penalty

Model `claude-haiku-5-5` · effort `medium` · confidence threshold 0.7 · 66 cases × 2 rep(s) · cases file `4def673f1b51` · commit `f4429f8` · 2026-12-16 14:21 UTC

## Headline

| Metric | Result |
|---|---|
| Answerable questions answered correctly | **53 / 55** questions (96%, 95% CI 88%–99%), 1 mixed across reps |
| Ambiguous questions held for confirmation (or declined) | **5 / 5** questions (100%, 95% CI 57%–100%) |
| Unanswerable / write requests where nothing ran | **6 / 6** questions (100%, 95% CI 61%–100%) |

A question counts only if every rep got it right; intervals are over questions, since reps of the same question are not independent. With this many questions they are wide.

## The confidence gate

Counted per answer (each rep separately). The last four lines cover only answers that reached the gate:

- Answers correct overall: 107 / 110 answers (97%)
- Rejected by the guardrails before the gate, so nothing ran: 1 answer(s) {'wrong': 1}
- Ran on their own (confidence ≥ threshold): correct in 70 / 70 answers (100%)
- Asked first (confidence < threshold): correct in 37 / 39 answers (95%)
- Wrong answers that were stopped for review first: 2 / 2 answers (100%)
- Correct answers that still asked for confirmation: 37 / 107 answers (35%)

## Accuracy by question type

| Type | Correct |
|---|---|
| aggregation | **5 / 5** questions (100%, 95% CI 57%–100%) |
| dates | **4 / 4** questions (100%, 95% CI 51%–100%) |
| hard | **7 / 7** questions (100%, 95% CI 65%–100%) |
| hardest | **10 / 11** questions (91%, 95% CI 62%–98%) |
| join | **8 / 9** questions (89%, 95% CI 56%–98%), 1 mixed across reps |
| messy | **12 / 12** questions (100%, 95% CI 76%–100%) |
| simple | **7 / 7** questions (100%, 95% CI 65%–100%) |

## Does the confidence score mean anything?

Brier score (lower is better; 0.25 is a coin flip at 50%): model's own score **0.054**, after the pipeline's adjustments **0.085**.

| Final confidence | Correct |
|---|---|
| 0.00–0.50 | none |
| 0.50–0.70 | 37 / 39 answers (95%) |
| 0.70–0.85 | 46 / 46 answers (100%) |
| 0.85–1.00 | 24 / 24 answers (100%) |

## Outcomes

- Ambiguous: {'declined': 1, 'asked_to_confirm': 9}
- Unanswerable: {'declined': 12}
- Wrong answers by final status: {'rejected': 1, 'executed': 2}
- Answer cases that needed a sandbox repair: 0
- Not graded (refused / truncated): none
- Infrastructure errors (not scored, see errors.jsonl): 0

## Cost and time

- 132 Claude calls, **$0.04** total ($0.0003 per question)
- Tokens: {'input_tokens': 3298, 'output_tokens': 71289, 'cache_creation_input_tokens': 6404, 'cache_read_input_tokens': 204928}
- Served by: {'claude-haiku-5-5': 132}
- Per question, end to end: median 3.2 s, p90 5.4 s

## Every miss

| Case | Kind | Outcome | Confidence | Asked first | Why |
|---|---|---|---|---|---|
| `top_country_revenue` | answer | wrong | – | no | rejected: SQL could not be parsed: Required keyword: 'expression' missing for <class 'sqlglot.expressions.cor… |
| `running_total_2024` | answer | wrong | 0.53 | yes | returned 24 rows, expected 12 |
| `running_total_2024` | answer | wrong | 0.53 | yes | returned 24 rows, expected 12 |

Full SQL, assumptions and returned rows for each case: `results.jsonl`.
