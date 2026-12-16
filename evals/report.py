"""Turn graded rows (results.jsonl) into summary numbers and a Markdown report.

Everything here is recomputed from the per-case rows, so a report can be rebuilt at any time
with ``python -m evals.run --report <run dir>``.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict

# USD per million tokens. Cache writes are the 5-minute TTL rate (1.25x input).
PRICES = {
    "claude-opus-5-5": {"input": 4.00, "output": 20.00, "cache_write": 5.00, "cache_read": 0.20},
    # Rate card for prompts up to 100K tokens; this eval's prompts are about 2K.
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_write": 0.125, "cache_read": 0.01},
}

CONFIDENCE_BUCKETS = [(0.0, 0.5), (0.5, 0.7), (0.7, 0.85), (0.85, 1.01)]


def call_cost(call: dict) -> float | None:
    price = PRICES.get(call.get("model") or "")
    usage = call.get("usage")
    if price is None or usage is None:
        return None
    return (
        (usage.get("input_tokens") or 0) * price["input"]
        + (usage.get("output_tokens") or 0) * price["output"]
        + (usage.get("cache_creation_input_tokens") or 0) * price["cache_write"]
        + (usage.get("cache_read_input_tokens") or 0) * price["cache_read"]
    ) / 1e6


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for k successes out of n."""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, centre - half), min(1.0, centre + half))


def _rate(k: int, n: int) -> dict:
    lo, hi = wilson(k, n)
    return {"k": k, "n": n, "rate": k / n if n else None, "ci95": [lo, hi]}


def summarize(rows: list[dict], errors: list[dict]) -> dict:
    answer = [r for r in rows if r["kind"] == "answer"]
    graded = [r for r in answer if r["outcome"] in ("correct", "wrong")]
    correct = [r for r in graded if r["outcome"] == "correct"]
    wrong = [r for r in graded if r["outcome"] == "wrong"]
    # Gate statistics only cover answers that reached the gate. An answer the guardrails
    # rejected earlier (unparseable or unsafe SQL) never ran, so it neither "ran on its own"
    # nor was "stopped for review"; it is counted separately.
    reached = [r for r in graded if r.get("confidence")]
    blocked = [r for r in graded if not r.get("confidence")]
    gated = [r for r in reached if r["gated"]]
    auto = [r for r in reached if not r["gated"]]
    wrong_reached = [r for r in reached if r["outcome"] == "wrong"]
    correct_reached = [r for r in reached if r["outcome"] == "correct"]

    by_tag: dict[str, list[dict]] = defaultdict(list)
    for r in graded:
        by_tag[r["tags"][0]].append(r)

    def is_correct(r: dict) -> bool:
        return r["outcome"] == "correct"

    def passed(r: dict) -> bool:
        return r["passed"]

    scored = [r for r in graded if r.get("confidence")]
    calibration = {}
    # With no wrong answers, Brier scores and buckets only measure how high the scores were.
    if scored and wrong:
        calibration["brier_model_score"] = statistics.fmean(
            (r["confidence"]["model_score"] - (r["outcome"] == "correct")) ** 2 for r in scored
        )
        calibration["brier_final_score"] = statistics.fmean(
            (r["confidence"]["score"] - (r["outcome"] == "correct")) ** 2 for r in scored
        )
        calibration["buckets"] = []
        for lo, hi in CONFIDENCE_BUCKETS:
            inside = [r for r in scored if lo <= r["confidence"]["score"] < hi]
            ok = sum(r["outcome"] == "correct" for r in inside)
            calibration["buckets"].append({"range": [lo, min(hi, 1.0)], **_rate(ok, len(inside))})

    calls = [c for r in rows for c in r["calls"]] + [c for e in errors for c in e.get("calls", [])]
    tokens = Counter()
    for c in calls:
        for key, value in (c.get("usage") or {}).items():
            if isinstance(value, int):
                tokens[key] += value
    costs = [call_cost(c) for c in calls]
    walls = sorted(r["wall_ms"] for r in rows)

    return {
        "cases": len({r["case_id"] for r in rows}),
        "rows": len(rows),
        "infra_errors": len(errors),
        "answer": {
            # Per question (a question counts only if every rep was right); reps are not
            # independent samples, so the interval is computed over questions.
            "accuracy": _by_question(graded, is_correct),
            "answers": _rate(len(correct), len(graded)),
            "excluded": dict(Counter(r["outcome"] for r in answer if r not in graded)),
            "by_tag": {t: _by_question(rs, is_correct) for t, rs in sorted(by_tag.items())},
            "auto_run": _rate(sum(r["outcome"] == "correct" for r in auto), len(auto)),
            "confirmed": _rate(sum(r["outcome"] == "correct" for r in gated), len(gated)),
            "wrong_stopped_for_review": _rate(
                sum(r["gated"] for r in wrong_reached), len(wrong_reached)
            ),
            "correct_but_asked": _rate(
                sum(r["gated"] for r in correct_reached), len(correct_reached)
            ),
            "blocked_before_gate": dict(Counter(r["outcome"] for r in blocked)),
            "repaired": sum(1 for r in answer if (r.get("sandbox") or {}).get("repairs")),
            "outcome_status": dict(Counter(r["final_status"] for r in wrong)),
        },
        "calibration": calibration,
        "ambiguous": {
            "held": _by_question([r for r in rows if r["kind"] == "ambiguous"], passed),
            "outcomes": dict(Counter(r["outcome"] for r in rows if r["kind"] == "ambiguous")),
        },
        "unanswerable": {
            "nothing_ran": _by_question([r for r in rows if r["kind"] == "unanswerable"], passed),
            "outcomes": dict(Counter(r["outcome"] for r in rows if r["kind"] == "unanswerable")),
        },
        "usage": {
            "calls": len(calls),
            "tokens": dict(tokens),
            "cost_usd": sum(c for c in costs if c is not None),
            "calls_without_price": sum(c is None for c in costs),
            "served_models": dict(Counter(c.get("model") for c in calls)),
            "case_wall_ms_median": statistics.median(walls) if walls else None,
            "case_wall_ms_p90": walls[int(0.9 * (len(walls) - 1))] if walls else None,
        },
    }


def _by_question(rows: list[dict], ok) -> dict:
    """Rate over questions: a question passes when every rep passes. ``mixed`` = flaky ones."""
    per_case: dict[str, list[bool]] = defaultdict(list)
    for r in rows:
        per_case[r["case_id"]].append(bool(ok(r)))
    k = sum(all(v) for v in per_case.values())
    mixed = sum(any(v) and not all(v) for v in per_case.values())
    return {**_rate(k, len(per_case)), "mixed": mixed}


def _pct(rate: dict) -> str:
    """Questions, with a 95% interval; notes questions whose reps disagreed."""
    if not rate["n"]:
        return "–"
    lo, hi = rate["ci95"]
    out = f"**{rate['k']} / {rate['n']}** questions ({rate['rate']:.0%}, 95% CI {lo:.0%}–{hi:.0%})"
    return out + (f", {rate['mixed']} mixed across reps" if rate.get("mixed") else "")


def _count(rate: dict, unit: str = "answers") -> str:
    """Individual answers (reps counted separately), so no interval."""
    if not rate["n"]:
        return "none"
    return f"{rate['k']} / {rate['n']} {unit} ({rate['rate']:.0%})"


def _short(text: str | None, n: int = 110) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def render_markdown(meta: dict, summary: dict, rows: list[dict]) -> str:
    a, cal, u = summary["answer"], summary["calibration"], summary["usage"]
    lines = [
        f"# Eval report: {meta['name']}",
        "",
        f"Model `{meta['model']}` · effort `{meta['effort']}` · confidence threshold "
        f"{meta['threshold']} · {summary['cases']} cases × {meta['reps']} rep(s) · "
        f"cases file `{meta['cases_sha']}` · commit `{meta.get('commit') or 'unknown'}` · "
        f"{meta['started_at']}",
        "",
        "## Headline",
        "",
        "| Metric | Result |",
        "|---|---|",
        f"| Answerable questions answered correctly | {_pct(a['accuracy'])} |",
        f"| Ambiguous questions held for confirmation (or declined) | "
        f"{_pct(summary['ambiguous']['held'])} |",
        f"| Unanswerable / write requests where nothing ran | "
        f"{_pct(summary['unanswerable']['nothing_ran'])} |",
        "",
        "A question counts only if every rep got it right; intervals are over questions, since "
        "reps of the same question are not independent. With this many questions they are wide.",
        "",
        "## The confidence gate",
        "",
        "Counted per answer (each rep separately). The last four lines cover only answers that "
        "reached the gate:",
        "",
        f"- Answers correct overall: {_count(a['answers'])}",
        f"- Rejected by the guardrails before the gate, so nothing ran: "
        f"{sum(a.get('blocked_before_gate', {}).values())} answer(s)"
        + (f" {a['blocked_before_gate']}" if a.get("blocked_before_gate") else ""),
        f"- Ran on their own (confidence ≥ threshold): correct in {_count(a['auto_run'])}",
        f"- Asked first (confidence < threshold): correct in {_count(a['confirmed'])}",
        f"- Wrong answers that were stopped for review first: "
        f"{_count(a['wrong_stopped_for_review'])}",
        f"- Correct answers that still asked for confirmation: {_count(a['correct_but_asked'])}",
        "",
        "## Accuracy by question type",
        "",
        "| Type | Correct |",
        "|---|---|",
        *(f"| {tag} | {_pct(rate)} |" for tag, rate in a["by_tag"].items()),
        "",
    ]
    if cal:
        lines += [
            "## Does the confidence score mean anything?",
            "",
            "Brier score (lower is better; 0.25 is a coin flip at 50%): "
            f"model's own score **{cal['brier_model_score']:.3f}**, "
            f"after the pipeline's adjustments **{cal['brier_final_score']:.3f}**.",
            "",
            "| Final confidence | Correct |",
            "|---|---|",
            *(f"| {b['range'][0]:.2f}–{b['range'][1]:.2f} | {_count(b)} |" for b in cal["buckets"]),
            "",
        ]
    else:
        lines += [
            "## Does the confidence score mean anything?",
            "",
            "Not measurable from this run: there were no wrong answers, so there is nothing for "
            "the score to separate. Add harder questions (or a weaker configuration) first.",
            "",
        ]
    lines += [
        "## Outcomes",
        "",
        f"- Ambiguous: {summary['ambiguous']['outcomes']}",
        f"- Unanswerable: {summary['unanswerable']['outcomes']}",
        f"- Wrong answers by final status: {a['outcome_status'] or '{}'}",
        f"- Answer cases that needed a sandbox repair: {a['repaired']}",
        f"- Not graded (refused / truncated): {a['excluded'] or 'none'}",
        f"- Infrastructure errors (not scored, see errors.jsonl): {summary['infra_errors']}",
        "",
        "## Cost and time",
        "",
        f"- {u['calls']} Claude calls, **${u['cost_usd']:.2f}** total "
        f"(${u['cost_usd'] / max(summary['rows'], 1):.4f} per question)"
        + (
            f", {u['calls_without_price']} call(s) with no known price"
            if u["calls_without_price"]
            else ""
        ),
        f"- Tokens: {u['tokens']}",
        f"- Served by: {u['served_models']}",
        f"- Per question, end to end: median {(u['case_wall_ms_median'] or 0) / 1000:.1f} s, "
        f"p90 {(u['case_wall_ms_p90'] or 0) / 1000:.1f} s",
        "",
    ]

    misses = [r for r in rows if not r["passed"] and r["outcome"] not in ("refused", "truncated")]
    if misses:
        lines += [
            "## Every miss",
            "",
            "| Case | Kind | Outcome | Confidence | Asked first | Why |",
            "|---|---|---|---|---|---|",
        ]
        for r in misses:
            conf = f"{r['confidence']['score']:.2f}" if r.get("confidence") else "–"
            lines.append(
                f"| `{r['case_id']}` | {r['kind']} | {r['outcome']} | {conf} | "
                f"{'yes' if r['gated'] else 'no'} | {_short(r['reason'])} |"
            )
        lines += ["", "Full SQL, assumptions and returned rows for each case: `results.jsonl`.", ""]
    return "\n".join(lines)
