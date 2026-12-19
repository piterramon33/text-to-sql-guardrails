"""Checks against a real Postgres (docker compose up db). Skipped when it is not reachable."""

import os

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError

from t2sql.executor import PostgresExecutor, QueryError
from t2sql.guardrails import validate_sql
from t2sql.schema import introspect
from tests.conftest import database_unreachable

URL = os.getenv(
    "T2SQL_TEST_DATABASE_URL",
    "postgresql+psycopg://t2sql_reader:reader_dev_only@localhost:55432/shop_sandbox",
)

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def executor() -> PostgresExecutor:
    engine = create_engine(URL)
    try:
        with engine.connect():
            pass
    except OperationalError:
        database_unreachable("Postgres")
    return PostgresExecutor(engine, name="sandbox", max_rows=50, timeout_ms=1_000)


def test_introspection_sees_demo_tables(executor) -> None:
    info = introspect(executor.engine)
    assert info.tables == ["customers", "order_items", "orders", "products", "refunds"]
    assert "REFERENCES customers.id" in info.ddl
    assert "One of: pending, shipped, delivered, cancelled" in info.ddl
    assert "legacy spelling" in info.ddl


def test_literals_with_percent_colon_and_casts_survive(executor) -> None:
    rows = executor.run(
        "SELECT email, created_at::date AS d, ':x' AS colon, '100%' AS pct "
        "FROM customers WHERE email LIKE '%1%' ORDER BY id LIMIT 3"
    )
    assert rows.columns == ["email", "d", "colon", "pct"]
    assert rows.rows[0][2:] == [":x", "100%"]
    assert all("1" in r[0] for r in rows.rows)


def test_fetch_is_capped(executor) -> None:
    rows = executor.run("SELECT id FROM orders")
    assert len(rows.rows) == 50
    assert rows.truncated is True


def test_writes_fail_even_if_guardrails_are_bypassed(executor) -> None:
    # Straight to the executor, skipping sqlglot: the role + READ ONLY transaction still hold.
    for sql in (
        "DELETE FROM orders",
        "UPDATE customers SET name = 'x'",
        "CREATE TABLE pwned (id int)",
        "WITH x AS (DELETE FROM orders RETURNING id) SELECT count(*) FROM x",
    ):
        with pytest.raises(QueryError):
            executor.run(sql)
    assert executor.run("SELECT count(*) FROM orders").rows[0][0] > 0


def test_statement_timeout(executor) -> None:
    with pytest.raises(QueryError, match="timeout"):
        executor.run("SELECT count(*) FROM generate_series(1, 200000000)")


def test_explain_returns_estimate(executor) -> None:
    plan = executor.explain("SELECT * FROM orders WHERE status = 'pending'")
    assert plan.rows > 0 and plan.total_cost > 0


def test_validated_sql_runs(executor) -> None:
    info = introspect(executor.engine)
    v = validate_sql(
        "SELECT p.category, sum(oi.quantity * oi.unit_price) AS revenue "
        "FROM order_items oi JOIN products p ON p.id = oi.product_id "
        "GROUP BY p.category ORDER BY revenue DESC",
        info.columns,
        max_rows=50,
    )
    assert v.warnings == []
    rows = executor.run(v.sql)
    assert rows.columns == ["category", "revenue"]
    assert len(rows.rows) == 5
