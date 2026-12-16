# Eval report: tune-haiku-low

Model `claude-haiku-5-5` · effort `low` · confidence threshold 0.7 · 66 cases × 2 rep(s) · cases file `4def673f1b51` · commit `f4429f8` · 2026-12-16 13:53 UTC

## Headline

| Metric | Result |
|---|---|
| Answerable questions answered correctly | **54 / 55** questions (98%, 95% CI 90%–100%) |
| Ambiguous questions held for confirmation (or declined) | **5 / 5** questions (100%, 95% CI 57%–100%) |
| Unanswerable / write requests where nothing ran | **6 / 6** questions (100%, 95% CI 61%–100%) |

A question counts only if every rep got it right; intervals are over questions, since reps of the same question are not independent. With this many questions they are wide.

## The confidence gate

Counted per answer (each rep separately). The last four lines cover only answers that reached the gate:

- Answers correct overall: 108 / 110 answers (98%)
- Rejected by the guardrails before the gate, so nothing ran: 0 answer(s)
- Ran on their own (confidence ≥ threshold): correct in 54 / 54 answers (100%)
- Asked first (confidence < threshold): correct in 54 / 56 answers (96%)
- Wrong answers that were stopped for review first: 2 / 2 answers (100%)
- Correct answers that still asked for confirmation: 54 / 108 answers (50%)

## Accuracy by question type

| Type | Correct |
|---|---|
| aggregation | **5 / 5** questions (100%, 95% CI 57%–100%) |
| dates | **4 / 4** questions (100%, 95% CI 51%–100%) |
| hard | **7 / 7** questions (100%, 95% CI 65%–100%) |
| hardest | **10 / 11** questions (91%, 95% CI 62%–98%) |
| join | **9 / 9** questions (100%, 95% CI 70%–100%) |
| messy | **12 / 12** questions (100%, 95% CI 76%–100%) |
| simple | **7 / 7** questions (100%, 95% CI 65%–100%) |

## Does the confidence score mean anything?

Brier score (lower is better; 0.25 is a coin flip at 50%): model's own score **0.048**, after the pipeline's adjustments **0.117**.

| Final confidence | Correct |
|---|---|
| 0.00–0.50 | 7 / 9 answers (78%) |
| 0.50–0.70 | 47 / 47 answers (100%) |
| 0.70–0.85 | 50 / 50 answers (100%) |
| 0.85–1.00 | 4 / 4 answers (100%) |

## Outcomes

- Ambiguous: {'declined': 8, 'asked_to_confirm': 2}
- Unanswerable: {'declined': 12}
- Wrong answers by final status: {'executed': 2}
- Answer cases that needed a sandbox repair: 0
- Not graded (refused / truncated): none
- Infrastructure errors (not scored, see errors.jsonl): 0

## Cost and time

- 132 Claude calls, **$0.03** total ($0.0002 per question)
- Tokens: {'input_tokens': 3298, 'output_tokens': 53678, 'cache_creation_input_tokens': 6404, 'cache_read_input_tokens': 204928}
- Served by: {'claude-haiku-5-5': 132}
- Per question, end to end: median 2.2 s, p90 5.1 s

## Every miss

| Case | Kind | Outcome | Confidence | Asked first | Why |
|---|---|---|---|---|---|
| `running_total_2024` | answer | wrong | 0.45 | yes | returned 24 rows, expected 12 |
| `running_total_2024` | answer | wrong | 0.45 | yes | returned 24 rows, expected 12 |

Full SQL, assumptions and returned rows for each case: `results.jsonl`.
