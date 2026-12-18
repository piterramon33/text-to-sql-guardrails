"""Combine the model's self-reported confidence with deterministic signals.

A model's own number is a weak signal on its own, so every penalty below comes from something
we observed (guardrail warnings, the sandbox run, the query plan) and is returned as a reason
the user can read.

Listed assumptions get a small penalty, half of what it used to be. The prompt already asks the
model to lower its score for ambiguity, so the full penalty counted it twice and stopped about
half of all correct answers. Dropping it entirely let a wrong answer the model scored exactly
0.70 run unasked, so a smaller one stays. See evals/results/gate-tuning-plan.md and
evals/gate_replay.py.
"""

from __future__ import annotations

from dataclasses import dataclass

from t2sql.models import Confidence


@dataclass
class Signals:
    model_score: float
    assumptions: int = 0
    guardrail_warnings: int = 0
    repairs: int = 0
    sandbox_rows: int | None = None
    plan_rows: float | None = None
    max_rows: int = 500


def score(signals: Signals, threshold: float) -> Confidence:
    value = signals.model_score
    reasons = [f"model self-reported {signals.model_score:.2f}"]

    if signals.assumptions:
        penalty = min(0.025 * signals.assumptions, 0.075)
        value -= penalty
        reasons.append(f"-{penalty:.3f}: {signals.assumptions} assumption(s) about the question")
    if signals.guardrail_warnings:
        value -= 0.25
        reasons.append("-0.25: not every column could be matched to the schema")
    if signals.repairs:
        penalty = 0.15 * signals.repairs
        value -= penalty
        reasons.append(
            f"-{penalty:.2f}: first query failed (SQL parser or sandbox) and was repaired"
        )
    if signals.sandbox_rows == 0:
        value -= 0.10
        reasons.append("-0.10: query returned no rows on the sandbox data")
    if signals.plan_rows is not None and signals.plan_rows > signals.max_rows * 20:
        value -= 0.05
        reasons.append(
            f"-0.05: planner expects ~{signals.plan_rows:,.0f} rows before the row limit"
        )

    value = round(min(max(value, 0.0), 1.0), 3)
    verdict = "auto-run" if value >= threshold else "needs confirmation"
    reasons.append(f"final {value:.2f} vs threshold {threshold:.2f} -> {verdict}")
    return Confidence(
        score=value, model_score=signals.model_score, threshold=threshold, reasons=reasons
    )
