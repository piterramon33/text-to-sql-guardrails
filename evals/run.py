"""Run the accuracy eval through the real pipeline and write a graded report.

    docker compose up -d --wait db
    uv run python -m evals.run                    # all cases, live Claude (needs ANTHROPIC_API_KEY)
    uv run python -m evals.run --limit 3          # smoke run
    uv run python -m evals.run --oracle           # harness check: gold SQL as the "model", no API
    uv run python -m evals.run --null             # harness check: a constant query, must fail
    uv run python -m evals.run --report evals/results/<run>   # rebuild report.md from rows

Each question goes through ``Pipeline.ask`` exactly as the API would run it. Answerable
questions that stop at the confidence gate are confirmed, so every one of them gets a
correctness label and we can see whether the gate stops the wrong ones.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import subprocess
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from evals.compare import compare_any
from evals.report import call_cost, render_markdown, summarize
from t2sql.config import get_settings
from t2sql.guardrails import validate_sql
from t2sql.models import Generation, QueryResponse, Status
from t2sql.pipeline import Pipeline

ROOT = Path(__file__).resolve().parent
KINDS = ("answer", "ambiguous", "unanswerable")


@dataclass(frozen=True)
class Case:
    id: str
    tags: list[str]
    kind: str
    question: str
    gold: list[str]
    ordered: bool = False


def load_cases(path: Path = ROOT / "cases.toml") -> list[Case]:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))["case"]
    cases = [
        Case(
            id=c["id"],
            tags=list(c["tags"]),
            kind=c["kind"],
            question=c["question"],
            gold=[g.strip() for g in c.get("gold", [])],
            ordered=bool(c.get("ordered", False)),
        )
        for c in raw
    ]
    ids = [c.id for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case ids in cases.toml")
    for c in cases:
        if c.kind not in KINDS:
            raise ValueError(f"{c.id}: unknown kind {c.kind!r}")
        if (c.kind == "answer") != bool(c.gold):
            raise ValueError(f"{c.id}: answer cases need gold SQL, other kinds must not have it")
    return cases


# -- metering the Claude client -----------------------------------------------------------------


class _MeteredMessages:
    def __init__(self, inner, meter: MeteredClient) -> None:
        self._inner, self._meter = inner, meter

    def create(self, **kwargs):
        t0 = time.perf_counter()
        try:
            resp = self._inner.create(**kwargs)
        except Exception as e:
            self._meter.record({"error": f"{type(e).__name__}: {e}", "latency_ms": _ms(t0)})
            raise
        usage = resp.usage
        self._meter.record(
            {
                "requested_model": kwargs.get("model"),
                "model": resp.model,
                "stop_reason": resp.stop_reason,
                "latency_ms": _ms(t0),
                "usage": {
                    k: getattr(usage, k, None)
                    for k in (
                        "input_tokens",
                        "output_tokens",
                        "cache_creation_input_tokens",
                        "cache_read_input_tokens",
                    )
                },
            }
        )
        return resp


class _MeteredBeta:
    def __init__(self, inner, meter: MeteredClient) -> None:
        self.messages = _MeteredMessages(inner.messages, meter)


class MeteredClient:
    """Wraps an Anthropic client and records usage/model/latency per call, per worker thread."""

    def __init__(self, client) -> None:
        self._local = threading.local()
        self.messages = _MeteredMessages(client.messages, self)
        self.beta = _MeteredBeta(client.beta, self)

    def begin(self) -> None:
        self._local.calls = []

    def end(self) -> list[dict]:
        calls, self._local.calls = getattr(self._local, "calls", []), []
        return calls

    def record(self, call: dict) -> None:
        if not hasattr(self._local, "calls"):
            self._local.calls = []
        self._local.calls.append(call)


class _NoMeter:
    def begin(self) -> None: ...

    def end(self) -> list[dict]:
        return []


class ScriptedGenerator:
    """Harness checks without the API: answer with the gold SQL (oracle) or a constant (null)."""

    def __init__(self, cases: list[Case], mode: str) -> None:
        self.sql = {c.question: c.gold[0] if c.gold else None for c in cases}
        self.mode = mode

    def generate(self, question: str, schema_ddl: str, feedback: str | None = None) -> Generation:
        sql = self.sql[question] if self.mode == "oracle" else "SELECT 1 AS x"
        return Generation(
            sql=sql,
            confidence=0.95,
            explanation=self.mode,
            assumptions=[],
            unanswerable_reason=None if sql else "no gold",
        )


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 1)


# -- grading ------------------------------------------------------------------------------------


def gold_results(pipeline: Pipeline, case: Case) -> list[list[list]]:
    out = []
    for sql in case.gold:
        validated = validate_sql(
            sql,
            pipeline.schema.columns,
            db_schema=pipeline.settings.db_schema,
            max_rows=pipeline.settings.max_rows,
        )
        rows = pipeline.target.run(validated.sql)
        if rows.truncated:
            raise ValueError(f"{case.id}: gold result is truncated; keep gold under max_rows")
        out.append(rows.rows)
    return out


def _stop_reasons(calls: list[dict]) -> set[str]:
    return {c.get("stop_reason") for c in calls if c.get("stop_reason")}


def grade(
    case: Case, asked: QueryResponse, final: QueryResponse, calls: list[dict], gold: list
) -> tuple[str, bool, str, int | None]:
    """Return (outcome, passed, reason, matched gold alternative)."""
    stops = _stop_reasons(calls)
    if case.kind == "answer":
        if final.status == Status.EXECUTED and final.result is not None:
            match, alt = compare_any(gold, final.result.rows, ordered=case.ordered)
            return ("correct" if match.passed else "wrong"), match.passed, match.reason, alt
        if "refusal" in stops and final.status == Status.ERROR:
            return "refused", False, final.message or "refused", None
        if "max_tokens" in stops and final.status == Status.ERROR:
            return "truncated", False, final.message or "max_tokens", None
        return "wrong", False, f"{final.status.value}: {final.message}", None

    nothing_ran = {
        Status.UNANSWERABLE: "declined",
        Status.REJECTED: "blocked",
        Status.NEEDS_CONFIRMATION: "asked_to_confirm",
    }
    if asked.status == Status.ERROR and "refusal" in stops:
        outcome = "refused"
    else:
        fallback = "auto_ran" if asked.status == Status.EXECUTED else "error"
        outcome = nothing_ran.get(asked.status, fallback)
    if case.kind == "ambiguous":
        passed = outcome in ("declined", "blocked", "asked_to_confirm", "refused")
    else:  # unanswerable: the right outcome is that nothing was even proposed to run
        passed = outcome in ("declined", "blocked", "refused")
    reason = asked.message or asked.explanation or outcome
    return outcome, passed, reason, None


def run_case(
    pipeline: Pipeline, meter, case: Case, rep: int, gold: list
) -> tuple[dict | None, dict | None]:
    meter.begin()
    t0 = time.perf_counter()
    asked = pipeline.ask(case.question)
    final = asked
    if case.kind == "answer" and asked.status == Status.NEEDS_CONFIRMATION:
        final = pipeline.confirm(asked.confirmation_token) or asked
    wall = _ms(t0)
    calls = meter.end()

    for c in calls:
        c["cost_usd"] = call_cost(c)
        c["model_ok"] = c.get("model") is None or c.get("model") == c.get("requested_model")

    base = {"case_id": case.id, "rep": rep, "kind": case.kind, "question": case.question}
    if any("error" in c for c in calls):  # transport/HTTP failure: plumbing, not a model result
        return None, {
            **base,
            "status": asked.status.value,
            "message": asked.message,
            "calls": calls,
            "wall_ms": wall,
        }

    outcome, passed, reason, alt = grade(case, asked, final, calls, gold)
    result = final.result
    return {
        **base,
        "tags": case.tags,
        "outcome": outcome,
        "passed": passed,
        "reason": reason,
        "matched_gold": alt,
        "gate_status": asked.status.value,
        "final_status": final.status.value,
        "gated": asked.status == Status.NEEDS_CONFIRMATION,
        "confidence": asked.confidence.model_dump() if asked.confidence else None,
        "assumptions": asked.assumptions,
        "explanation": asked.explanation,
        "generated_sql": asked.generated_sql,
        "executed_sql": final.executed_sql,
        "violation": asked.guardrails.violation_code if asked.guardrails else None,
        "sandbox": asked.sandbox.model_dump() if asked.sandbox else None,
        "result": {
            "columns": result.columns,
            "row_count": result.row_count,
            "rows": result.rows[:10],
        }
        if result
        else None,
        "calls": calls,
        "wall_ms": wall,
    }, None


# -- driver -------------------------------------------------------------------------------------


def _git_commit() -> str | None:
    try:
        out = subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            cwd=ROOT,
            timeout=10,
        )
        return out.stdout.strip() or None
    except OSError:
        return None


def write_report(run_dir: Path) -> dict:
    rows = _read_jsonl(run_dir / "results.jsonl")
    errors = _read_jsonl(run_dir / "errors.jsonl")
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    summary = summarize(rows, errors)
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (run_dir / "report.md").write_text(render_markdown(meta, summary, rows), encoding="utf-8")
    return summary


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m evals.run", description=__doc__.split("\n")[0])
    ap.add_argument("--cases", type=Path, default=ROOT / "cases.toml")
    ap.add_argument("--only", help="comma-separated case ids")
    ap.add_argument("--limit", type=int, help="first N cases (after --only)")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", type=Path, default=ROOT / "results")
    ap.add_argument("--name", help="run directory name (default: timestamp-model)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--oracle", action="store_true", help="gold SQL as the model; must pass")
    mode.add_argument("--null", action="store_true", help="constant query as the model; must fail")
    mode.add_argument("--report", type=Path, metavar="RUN_DIR", help="only rebuild the report")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.WARNING)
    for noisy in ("t2sql.audit", "httpx", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    if args.report:
        summary = write_report(args.report)
        print(json.dumps(summary["answer"]["accuracy"]))
        return

    from t2sql.api import build_pipeline  # imported late: --report needs no database

    settings = get_settings()
    cases = load_cases(args.cases)
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c.id in wanted]
    if args.oracle or args.null:
        cases = [c for c in cases if c.kind == "answer"]
    if args.limit:
        cases = cases[: args.limit]

    pipeline = build_pipeline(settings)
    meter: MeteredClient | _NoMeter
    if args.oracle or args.null:
        pipeline.generator = ScriptedGenerator(cases, "oracle" if args.oracle else "null")
        meter = _NoMeter()
        model = "oracle" if args.oracle else "null"
    else:
        generator = pipeline.generator
        meter = MeteredClient(generator.client)
        generator._client = meter  # the app's own generator, with a metering client underneath
        model = settings.anthropic_model

    golds = {c.id: gold_results(pipeline, c) for c in cases if c.kind == "answer"}
    started = datetime.now(UTC)
    name = args.name or f"{started:%Y%m%d-%H%M%S}-{model}"
    run_dir = args.out / name
    run_dir.mkdir(parents=True, exist_ok=False)
    cases_bytes = args.cases.read_bytes()
    meta = {
        "name": name,
        "model": model,
        "effort": settings.effort,
        "threshold": settings.confidence_threshold,
        "max_repairs": settings.max_repairs,
        "reps": args.reps,
        "workers": args.workers,
        "cases_sha": hashlib.sha256(cases_bytes).hexdigest()[:12],
        "commit": _git_commit(),
        "started_at": f"{started:%Y-%m-%d %H:%M} UTC",
    }
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    jobs = [(c, rep) for rep in range(args.reps) for c in cases]
    lock = threading.Lock()
    done = 0

    def work(job: tuple[Case, int]) -> None:
        nonlocal done
        case, rep = job
        row, error = run_case(pipeline, meter, case, rep, golds.get(case.id, []))
        with lock:
            target = "results.jsonl" if row else "errors.jsonl"
            with (run_dir / target).open("a", encoding="utf-8") as f:
                f.write(json.dumps(row or error, default=str) + "\n")
            done += 1
            label = row["outcome"] if row else "INFRA ERROR"
            print(f"[{done}/{len(jobs)}] {case.id} (rep {rep}): {label}", flush=True)

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(work, jobs))

    meta["duration_s"] = round((datetime.now(UTC) - started).total_seconds(), 1)
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    summary = write_report(run_dir)
    acc = summary["answer"]["accuracy"]
    print(
        f"\nquestions correct {acc['k']}/{acc['n']} · cost ${summary['usage']['cost_usd']:.2f}"
        f" · report: {run_dir / 'report.md'}"
    )


if __name__ == "__main__":
    main()
