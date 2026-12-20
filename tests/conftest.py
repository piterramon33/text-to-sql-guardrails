from __future__ import annotations

import os
from collections.abc import Callable

import pytest

from t2sql.config import Settings
from t2sql.executor import PlanEstimate, QueryError, Rows
from t2sql.models import Generation
from t2sql.pipeline import Pipeline
from t2sql.schema import SchemaInfo

SCHEMA = SchemaInfo(
    ddl="TABLE customers\n  id integer PRIMARY KEY\n  name text\n  country text\n\n"
    "TABLE orders\n  id integer PRIMARY KEY\n  customer_id integer\n  status text",
    columns={
        "customers": {"id": "integer", "name": "text", "country": "text"},
        "orders": {"id": "integer", "customer_id": "integer", "status": "text"},
    },
)


def database_unreachable(what: str) -> None:
    """Skip a database test locally, but fail it where a database is required (CI).

    A skipped test reads as a pass in a green run, so CI sets T2SQL_REQUIRE_DATABASE.
    """
    message = f"{what} not reachable; run `docker compose up -d db`"
    if os.getenv("T2SQL_REQUIRE_DATABASE"):
        pytest.fail(message)
    pytest.skip(message)


def gen(sql: str | None, confidence: float = 0.95, assumptions=(), reason=None) -> Generation:
    return Generation(
        sql=sql,
        confidence=confidence,
        explanation="test",
        assumptions=list(assumptions),
        unanswerable_reason=reason,
    )


class FakeGenerator:
    """Returns queued generations in order; records each call's feedback."""

    def __init__(self, *generations: Generation) -> None:
        self.queue = list(generations)
        self.feedback: list[str | None] = []

    def generate(self, question: str, schema_ddl: str, feedback: str | None = None) -> Generation:
        self.feedback.append(feedback)
        return self.queue.pop(0)


class FakeExecutor:
    def __init__(
        self,
        name: str,
        *,
        rows: list[list] | None = None,
        fail_when: Callable[[str], str | None] | None = None,
        plan_cost: float = 10.0,
    ) -> None:
        self.name = name
        self.rows = [[1, "AR"]] if rows is None else rows
        self.fail_when = fail_when or (lambda sql: None)
        self.plan_cost = plan_cost
        self.ran: list[str] = []

    def explain(self, sql: str) -> PlanEstimate:
        return PlanEstimate(rows=len(self.rows), total_cost=self.plan_cost)

    def run(self, sql: str) -> Rows:
        if err := self.fail_when(sql):
            raise QueryError(err)
        self.ran.append(sql)
        return Rows(columns=["id", "country"], rows=self.rows, truncated=False, duration_ms=1.0)


@pytest.fixture
def settings() -> Settings:
    # api_keys is pinned so a key in the developer's own environment or .env can't change results.
    return Settings(confidence_threshold=0.7, max_rows=100, max_repairs=1, api_keys=None)


@pytest.fixture
def make_pipeline(settings: Settings):
    def factory(generator, sandbox=None, target=None, store=None) -> Pipeline:
        return Pipeline(
            generator=generator,
            schema=SCHEMA,
            sandbox=sandbox or FakeExecutor("sandbox"),
            target=target or FakeExecutor("target"),
            settings=settings,
            store=store,
        )

    return factory
