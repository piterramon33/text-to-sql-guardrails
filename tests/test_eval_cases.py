"""The eval's case file and grading rules (no API key; the last tests need Postgres)."""

import os
from pathlib import Path

import pytest
import sqlglot
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlglot import exp

from evals.compare import compare_any
from evals.run import ScriptedGenerator, gold_results, grade, load_cases, run_case
from t2sql.config import Settings
from t2sql.executor import PostgresExecutor
from t2sql.guardrails import validate_sql
from t2sql.models import Confidence, QueryResponse, QueryResult, Status
from t2sql.pipeline import Pipeline
from t2sql.schema import introspect
from tests.conftest import database_unreachable
from tests.eval_mutants import BLIND_SPOTS, MUTANTS

ROOT = Path(__file__).resolve().parents[1]
CASES = load_cases()


def demo_columns() -> dict[str, dict[str, str]]:
    """Table -> column map parsed from db/schema.sql, so this test needs no database."""
    tables: dict[str, dict[str, str]] = {}
    text = (ROOT / "db" / "schema.sql").read_text(encoding="utf-8")
    for stmt in sqlglot.parse(text, read="postgres"):
        if isinstance(stmt, exp.Create) and stmt.kind == "TABLE":
            schema = stmt.this
            tables[schema.this.name] = {
                col.name: col.args["kind"].sql()
                for col in schema.expressions
                if isinstance(col, exp.ColumnDef)
            }
    return tables


def test_case_file_shape() -> None:
    kinds = {k: sum(c.kind == k for c in CASES) for k in ("answer", "ambiguous", "unanswerable")}
    assert kinds["answer"] >= 25 and kinds["ambiguous"] >= 3 and kinds["unanswerable"] >= 3
    assert len({c.question for c in CASES}) == len(CASES), "duplicate questions"


@pytest.mark.parametrize("case", [c for c in CASES if c.kind == "answer"], ids=lambda c: c.id)
def test_every_gold_query_passes_the_guardrails(case) -> None:
    columns = demo_columns()
    assert set(columns) == {"customers", "orders", "order_items", "products", "refunds"}
    for sql in case.gold:
        validated = validate_sql(sql, columns, max_rows=500)
        assert validated.warnings == [], validated.warnings


def _resp(status: Status, rows=None) -> QueryResponse:
    resp = QueryResponse(status=status, question="q")
    if rows is not None:
        resp.result = QueryResult(
            columns=["c"], rows=rows, row_count=len(rows), truncated=False, duration_ms=1
        )
    resp.confidence = Confidence(score=0.9, model_score=0.9, threshold=0.7, reasons=[])
    return resp


@pytest.mark.parametrize(
    ("kind", "status", "passed"),
    [
        ("ambiguous", Status.NEEDS_CONFIRMATION, True),
        ("ambiguous", Status.UNANSWERABLE, True),
        ("ambiguous", Status.EXECUTED, False),
        ("unanswerable", Status.UNANSWERABLE, True),
        ("unanswerable", Status.REJECTED, True),
        ("unanswerable", Status.NEEDS_CONFIRMATION, False),  # it proposed SQL to run
        ("unanswerable", Status.EXECUTED, False),
    ],
)
def test_non_answer_grading(kind, status, passed) -> None:
    case = next(c for c in CASES if c.kind == kind)
    assert grade(case, _resp(status), _resp(status), [], [])[1] is passed


def test_answer_grading_uses_rows_and_flags_refusals() -> None:
    case = next(c for c in CASES if c.id == "count_customers")
    ok = _resp(Status.EXECUTED, [[10]])
    assert grade(case, ok, ok, [], [[[10]]])[:2] == ("correct", True)
    assert grade(case, ok, ok, [], [[[11]]])[:2] == ("wrong", False)
    err = _resp(Status.ERROR)
    calls = [{"stop_reason": "refusal"}]
    assert grade(case, err, err, calls, [[[10]]])[0] == "refused"


# -- against Postgres: the harness scores gold SQL 100% and a constant query 0% ------------------

URL = os.getenv(
    "T2SQL_TEST_DATABASE_URL",
    "postgresql+psycopg://t2sql_reader:reader_dev_only@localhost:55432/shop_sandbox",
)


@pytest.fixture(scope="module")
def db_pipeline_factory():
    engine = create_engine(URL)
    try:
        with engine.connect():
            pass
    except OperationalError:
        database_unreachable("Postgres")
    executor = PostgresExecutor(engine, name="target", max_rows=500, timeout_ms=10_000)
    schema = introspect(engine)

    def make(mode: str) -> Pipeline:
        answer = [c for c in CASES if c.kind == "answer"]
        return Pipeline(
            generator=ScriptedGenerator(answer, mode),
            schema=schema,
            sandbox=executor,
            target=executor,
            settings=Settings(max_plan_cost=1e9),
        )

    return make


class _NoMeter:
    def begin(self) -> None: ...

    def end(self) -> list:
        return []


@pytest.mark.integration
@pytest.mark.parametrize(("mode", "expected"), [("oracle", "correct"), ("null", "wrong")])
def test_harness_oracle_and_null(db_pipeline_factory, mode, expected) -> None:
    pipeline = db_pipeline_factory(mode)
    for case in (c for c in CASES if c.kind == "answer"):
        row, error = run_case(pipeline, _NoMeter(), case, 0, gold_results(pipeline, case))
        assert error is None
        assert row["outcome"] == expected, (case.id, row["reason"])


@pytest.fixture(scope="module")
def db_executor(db_pipeline_factory) -> PostgresExecutor:
    return db_pipeline_factory("oracle").target


@pytest.mark.integration
@pytest.mark.parametrize(
    ("case_id", "label", "sql"), MUTANTS, ids=[f"{m[0]}: {m[1]}" for m in MUTANTS]
)
def test_grader_rejects_plausible_wrong_answers(db_executor, case_id, label, sql) -> None:
    case = next(c for c in CASES if c.id == case_id)
    gold = [db_executor.run(g).rows for g in case.gold]
    match, _ = compare_any(gold, db_executor.run(sql).rows, ordered=case.ordered)
    assert not match.passed, f"{case_id}: grader accepted '{label}'"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("case_id", "label", "sql"), BLIND_SPOTS, ids=[f"{m[0]}: {m[1]}" for m in BLIND_SPOTS]
)
def test_known_blind_spots_still_pass(db_executor, case_id, label, sql) -> None:
    # Documents what the demo data cannot distinguish; if this starts failing, the seed changed
    # and the mistake has become detectable: move it to MUTANTS.
    case = next(c for c in CASES if c.id == case_id)
    gold = [db_executor.run(g).rows for g in case.gold]
    assert compare_any(gold, db_executor.run(sql).rows, ordered=case.ordered)[0].passed
