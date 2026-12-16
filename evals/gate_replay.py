"""Replay the confirmation gate on stored eval runs with different assumption penalties.

The gate is a function of signals the runner logs: the model's own score, how many assumptions
it listed, and every other penalty applied. The runner confirms every gated answer, so each
answer is graded whether it stopped or not, and the replay is exact. It costs nothing to run.

    uv run python -m evals.gate_replay evals/results/<run> [more runs...]

See evals/results/gate-tuning-plan.md for how the candidates were chosen and judged.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

# Penalty per assumption and its cap, for each candidate.
CANDIDATES = {
    "A original": (0.05, 0.15),
    "B (current)": (0.025, 0.075),
    "C no penalty": (0.0, 0.0),
}
PENALTY = re.compile(r"^-(\d+\.\d+): (.*)$")


def replay(row: dict, per: float, cap: float) -> float | None:
    """The score this row would get with a different assumption penalty, or None if no gate ran."""
    conf = row.get("confidence")
    if not conf:
        return None
    other = 0.0
    for reason in conf["reasons"]:
        m = PENALTY.match(reason)
        if m and "assumption" not in m.group(2):
            other += float(m.group(1))
    value = conf["model_score"] - other - min(per * len(row.get("assumptions") or []), cap)
    return round(min(max(value, 0.0), 1.0), 3)


def check_replay(rows: list[dict]) -> int:
    """One of the candidates (the rule the run used) must reproduce every stored score.

    Runs differ in which rule they used, so a row passes if any candidate reproduces it.
    Returns how many rows were checked.
    """
    checked = 0
    for r in rows:
        if not r.get("confidence"):
            continue
        want = r["confidence"]["score"]
        if not any(abs(replay(r, per, cap) - want) <= 0.001 for per, cap in CANDIDATES.values()):
            raise SystemExit(f"replay mismatch on {r['case_id']} rep {r['rep']}: stored {want}")
        checked += 1
    return checked


def summarize(rows: list[dict], per: float, cap: float) -> dict:
    threshold = next(r["confidence"]["threshold"] for r in rows if r.get("confidence"))
    asks_correct = correct = 0
    wrong_ran: set[str] = set()
    wrong_questions: set[str] = set()
    held: dict[str, bool] = defaultdict(lambda: True)
    for r in rows:
        value = replay(r, per, cap)
        stops = value is not None and value < threshold
        if r["kind"] == "answer" and r.get("passed") is not None and value is not None:
            if r["passed"]:
                correct += 1
                asks_correct += stops
            else:
                wrong_questions.add(r["case_id"])
                if not stops:
                    wrong_ran.add(r["case_id"])
        elif r["kind"] == "ambiguous":
            # Declined answers never reach the gate and count as held.
            held[r["case_id"]] &= value is None or stops
    return {
        "asks_on_correct": asks_correct,
        "correct": correct,
        "wrong_questions": sorted(wrong_questions),
        "wrong_ran_unasked": sorted(wrong_ran),
        "ambiguous_held": sum(held.values()),
        "ambiguous": len(held),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs", nargs="+", type=Path)
    args = parser.parse_args()
    for run in args.runs:
        rows = [
            json.loads(line)
            for line in (run / "results.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        print(f"\n{run.name}  (replay matches all {check_replay(rows)} stored scores)")
        for name, (per, cap) in CANDIDATES.items():
            s = summarize(rows, per, cap)
            pct = 100 * s["asks_on_correct"] / max(s["correct"], 1)
            print(
                f"  {name:10} asks on correct {s['asks_on_correct']:3}/{s['correct']} ({pct:4.1f}%)"
                f" · wrong questions that ran unasked {len(s['wrong_ran_unasked'])}"
                f"/{len(s['wrong_questions'])} {s['wrong_ran_unasked'] or ''}"
                f" · ambiguous held {s['ambiguous_held']}/{s['ambiguous']}"
            )


if __name__ == "__main__":
    main()
