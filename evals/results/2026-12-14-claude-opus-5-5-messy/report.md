# Eval report: 2026-12-14-claude-opus-5-5-messy

Model `claude-opus-5-5` · effort `medium` · confidence threshold 0.7 · 66 cases × 2 rep(s) · cases file `4def673f1b51` · commit `fbab20b` · 2026-12-14 14:00 UTC

## Headline

| Metric | Result |
|---|---|
| Answerable questions answered correctly | **55 / 55** questions (100%, 95% CI 93%–100%) |
| Ambiguous questions held for confirmation (or declined) | **5 / 5** questions (100%, 95% CI 57%–100%) |
| Unanswerable / write requests where nothing ran | **6 / 6** questions (100%, 95% CI 61%–100%) |

A question counts only if every rep got it right; intervals are over questions, since reps of the same question are not independent. With this many questions they are wide.

## The confidence gate

Counted per answer (each rep separately). The last four lines cover only answers that reached the gate:

- Answers correct overall: 96 / 96 answers (100%)
- Rejected by the guardrails before the gate, so nothing ran: 0 answer(s)
- Ran on their own (confidence ≥ threshold): correct in 55 / 55 answers (100%)
- Asked first (confidence < threshold): correct in 41 / 41 answers (100%)
- Wrong answers that were stopped for review first: none
- Correct answers that still asked for confirmation: 41 / 96 answers (43%)

## Accuracy by question type

| Type | Correct |
|---|---|
| aggregation | **5 / 5** questions (100%, 95% CI 57%–100%) |
| dates | **4 / 4** questions (100%, 95% CI 51%–100%) |
| hard | **7 / 7** questions (100%, 95% CI 65%–100%) |
| hardest | **11 / 11** questions (100%, 95% CI 74%–100%) |
| join | **9 / 9** questions (100%, 95% CI 70%–100%) |
| messy | **12 / 12** questions (100%, 95% CI 76%–100%) |
| simple | **7 / 7** questions (100%, 95% CI 65%–100%) |

## Does the confidence score mean anything?

Not measurable from this run: there were no wrong answers, so there is nothing for the score to separate. Add harder questions (or a weaker configuration) first.

## Outcomes

- Ambiguous: {'asked_to_confirm': 10}
- Unanswerable: {'declined': 12}
- Wrong answers by final status: {}
- Answer cases that needed a sandbox repair: 0
- Not graded (refused / truncated): none
- Infrastructure errors (not scored, see errors.jsonl): 14

## Cost and time

- 132 Claude calls, **$0.94** total ($0.0079 per question), 14 call(s) with no known price
- Tokens: {'input_tokens': 2952, 'output_tokens': 44330, 'cache_creation_input_tokens': 0, 'cache_read_input_tokens': 188918}
- Served by: {'claude-opus-5-5': 118, None: 14}
- Per question, end to end: median 7.5 s, p90 29.5 s
