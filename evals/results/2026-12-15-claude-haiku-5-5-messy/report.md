# Eval report: 2026-12-15-claude-haiku-5-5-messy

Model `claude-haiku-5-5` · effort `medium` · confidence threshold 0.7 · 66 cases × 2 rep(s) · cases file `4def673f1b51` · commit `cb5b028` · 2026-12-15 14:13 UTC

## Headline

| Metric | Result |
|---|---|
| Answerable questions answered correctly | **54 / 55** questions (98%, 95% CI 90%–100%) |
| Ambiguous questions held for confirmation (or declined) | **5 / 5** questions (100%, 95% CI 57%–100%) |
| Unanswerable / write requests where nothing ran | **6 / 6** questions (100%, 95% CI 61%–100%) |

A question counts only if every rep got it right; intervals are over questions, since reps of the same question are not independent. With this many questions they are wide.

## The confidence gate

Counted per answer (each rep separately). The last four lines cover only answers that reached the gate:

- Answers correct overall: 102 / 104 answers (98%)
- Rejected by the guardrails before the gate, so nothing ran: 0 answer(s)
- Ran on their own (confidence ≥ threshold): correct in 42 / 42 answers (100%)
- Asked first (confidence < threshold): correct in 60 / 62 answers (97%)
- Wrong answers that were stopped for review first: 2 / 2 answers (100%)
- Correct answers that still asked for confirmation: 60 / 102 answers (59%)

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

Brier score (lower is better; 0.25 is a coin flip at 50%): model's own score **0.056**, after the pipeline's adjustments **0.130**.

| Final confidence | Correct |
|---|---|
| 0.00–0.50 | 7 / 9 answers (78%) |
| 0.50–0.70 | 53 / 53 answers (100%) |
| 0.70–0.85 | 37 / 37 answers (100%) |
| 0.85–1.00 | 5 / 5 answers (100%) |

## Outcomes

- Ambiguous: {'asked_to_confirm': 8, 'declined': 2}
- Unanswerable: {'declined': 12}
- Wrong answers by final status: {'executed': 2}
- Answer cases that needed a sandbox repair: 0
- Not graded (refused / truncated): none
- Infrastructure errors (not scored, see errors.jsonl): 6

## Cost and time

- 132 Claude calls, **$0.04** total ($0.0003 per question), 6 call(s) with no known price
- Tokens: {'input_tokens': 3168, 'output_tokens': 67950, 'cache_creation_input_tokens': 0, 'cache_read_input_tokens': 201726}
- Served by: {'claude-haiku-5-5': 126, None: 6}
- Per question, end to end: median 4.5 s, p90 15.4 s

## Every miss

| Case | Kind | Outcome | Confidence | Asked first | Why |
|---|---|---|---|---|---|
| `running_total_2024` | answer | wrong | 0.45 | yes | returned 24 rows, expected 12 |
| `running_total_2024` | answer | wrong | 0.45 | yes | returned 24 rows, expected 12 |

Full SQL, assumptions and returned rows for each case: `results.jsonl`.
