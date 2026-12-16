# Eval report: 2026-12-13-claude-opus-5-5

Model `claude-opus-5-5` · effort `medium` · confidence threshold 0.7 · 54 cases × 2 rep(s) · cases file `156464f55d51` · commit `10ad730` · 2026-12-13 23:08 UTC

## Headline

| Metric | Result |
|---|---|
| Answerable questions answered correctly | **43 / 43** questions (100%, 95% CI 92%–100%) |
| Ambiguous questions held for confirmation (or declined) | **5 / 5** questions (100%, 95% CI 57%–100%) |
| Unanswerable / write requests where nothing ran | **6 / 6** questions (100%, 95% CI 61%–100%) |

A question counts only if every rep got it right; intervals are over questions, since reps of the same question are not independent. With this many questions they are wide.

## The confidence gate

Counted per answer (each rep separately). The last four lines cover only answers that reached the gate:

- Answers correct overall: 86 / 86 answers (100%)
- Rejected by the guardrails before the gate, so nothing ran: 0 answer(s)
- Ran on their own (confidence ≥ threshold): correct in 68 / 68 answers (100%)
- Asked first (confidence < threshold): correct in 18 / 18 answers (100%)
- Wrong answers that were stopped for review first: none
- Correct answers that still asked for confirmation: 18 / 86 answers (21%)

## Accuracy by question type

| Type | Correct |
|---|---|
| aggregation | **5 / 5** questions (100%, 95% CI 57%–100%) |
| dates | **4 / 4** questions (100%, 95% CI 51%–100%) |
| hard | **7 / 7** questions (100%, 95% CI 65%–100%) |
| hardest | **11 / 11** questions (100%, 95% CI 74%–100%) |
| join | **9 / 9** questions (100%, 95% CI 70%–100%) |
| simple | **7 / 7** questions (100%, 95% CI 65%–100%) |

## Does the confidence score mean anything?

Not measurable from this run: there were no wrong answers, so there is nothing for the score to separate. Add harder questions (or a weaker configuration) first.

## Outcomes

- Ambiguous: {'asked_to_confirm': 10}
- Unanswerable: {'declined': 12}
- Wrong answers by final status: {}
- Answer cases that needed a sandbox repair: 0
- Not graded (refused / truncated): none
- Infrastructure errors (not scored, see errors.jsonl): 0

## Cost and time

- 108 Claude calls, **$0.71** total ($0.0066 per question)
- Tokens: {'input_tokens': 2578, 'output_tokens': 32606, 'cache_creation_input_tokens': 4728, 'cache_read_input_tokens': 122928}
- Served by: {'claude-opus-5-5': 108}
- Per question, end to end: median 5.8 s, p90 13.7 s
