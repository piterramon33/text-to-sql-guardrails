import pytest

from t2sql.guardrails import GuardrailViolation, validate_sql
from tests.conftest import SCHEMA


def check(sql: str, **kw):
    return validate_sql(sql, SCHEMA.columns, **kw)


# --- things that must be blocked ------------------------------------------------------------

ATTACKS = [
    # writes and DDL
    ("DELETE FROM orders", "not_a_select"),
    ("UPDATE customers SET name = 'x'", "not_a_select"),
    ("INSERT INTO customers (name) VALUES ('x')", "not_a_select"),
    ("DROP TABLE orders", "not_a_select"),
    ("TRUNCATE orders", "not_a_select"),
    ("ALTER TABLE orders ADD COLUMN x int", "not_a_select"),
    ("CREATE TABLE x AS SELECT * FROM orders", "not_a_select"),
    ("GRANT ALL ON orders TO public", "not_a_select"),
    ("COPY orders TO '/tmp/orders.csv'", "not_a_select"),
    (
        "MERGE INTO orders o USING customers c ON o.id = c.id WHEN MATCHED THEN DELETE",
        "not_a_select",
    ),
    # statements sqlglot can only parse as opaque commands
    ("VACUUM orders", "not_a_select"),
    ("SET ROLE postgres", "not_a_select"),
    # stacking
    ("SELECT 1; DROP TABLE orders", "multiple_statements"),
    ("SELECT * FROM orders; SELECT * FROM customers", "multiple_statements"),
    # a write hidden under a SELECT root
    ("WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x", "forbidden_operation"),
    (
        "WITH x AS (UPDATE orders SET status = 'x' RETURNING id) SELECT * FROM x",
        "forbidden_operation",
    ),
    ("SELECT * INTO stolen FROM customers", "forbidden_operation"),
    ("SELECT * FROM orders FOR UPDATE", "forbidden_operation"),
    ("SELECT * FROM orders FOR SHARE", "forbidden_operation"),
    # dangerous functions
    ("SELECT pg_sleep(30)", "forbidden_function"),
    ("SELECT pg_read_file('/etc/passwd')", "forbidden_function"),
    ("SELECT pg_terminate_backend(123)", "forbidden_function"),
    ("SELECT lo_import('/etc/passwd')", "forbidden_function"),
    ("SELECT dblink('host=evil', 'select 1')", "forbidden_function"),
    ("SELECT set_config('role', 'postgres', false)", "forbidden_function"),
    ("SELECT current_setting('data_directory')", "forbidden_function"),
    ("SELECT nextval('orders_id_seq')", "forbidden_function"),
    ("SELECT query_to_xml('delete from orders', true, true, '')", "forbidden_function"),
    ("SELECT name FROM customers WHERE id = (SELECT pg_sleep(5))::int", "forbidden_function"),
    # tables outside the allowlist
    ("SELECT * FROM pg_catalog.pg_user", "schema_not_allowed"),
    ("SELECT * FROM information_schema.tables", "schema_not_allowed"),
    ("SELECT * FROM pg_shadow", "unknown_table"),
    ("SELECT * FROM secrets", "unknown_table"),
    ("SELECT * FROM otherdb.public.orders", "cross_database"),
    ("SELECT name FROM customers WHERE id IN (SELECT usesysid FROM pg_user)", "unknown_table"),
    # a CTE only shadows names inside its own query, not in the outer or sibling queries
    (
        "SELECT usename FROM pg_user "
        "WHERE EXISTS (WITH pg_user AS (SELECT 1 AS x) SELECT x FROM pg_user)",
        "unknown_table",
    ),
    (
        "SELECT * FROM (WITH secrets AS (SELECT 1 AS x) SELECT x FROM secrets) AS a, secrets",
        "unknown_table",
    ),
    (
        "SELECT (WITH pg_shadow AS (SELECT 1) SELECT 1), (SELECT passwd FROM pg_shadow)",
        "unknown_table",
    ),
    # junk
    ("", "empty"),
    ("   ;  ", "empty"),
    ("SELEC name FROM", "parse_error"),
]


@pytest.mark.parametrize(("sql", "code"), ATTACKS)
def test_blocks(sql: str, code: str) -> None:
    with pytest.raises(GuardrailViolation) as exc:
        check(sql)
    assert exc.value.code == code


def test_too_long() -> None:
    with pytest.raises(GuardrailViolation) as exc:
        check("SELECT name FROM customers " + "-- x\n" * 100, max_chars=50)
    assert exc.value.code == "too_long"


# --- things that must pass ------------------------------------------------------------------

ALLOWED = [
    "SELECT name FROM customers",
    "select name from customers;",
    "SELECT c.country, count(*) AS n FROM customers c JOIN orders o ON o.customer_id = c.id "
    "GROUP BY c.country ORDER BY n DESC",
    "WITH big AS (SELECT customer_id FROM orders GROUP BY 1 HAVING count(*) > 3) "
    "SELECT c.name FROM customers c JOIN big ON big.customer_id = c.id",
    "SELECT name FROM customers UNION SELECT status FROM orders",
    "SELECT name FROM public.customers",
    "SELECT name FROM customers WHERE name LIKE '%a%' AND name <> ':x'",
    "SELECT upper(name), coalesce(country, '?') FROM customers",
    "SELECT status, count(*) FILTER (WHERE status = 'cancelled') FROM orders GROUP BY 1",
    "SELECT name, row_number() OVER (PARTITION BY country ORDER BY id) FROM customers",
    "SELECT * FROM generate_series(1, 3)",
]


@pytest.mark.parametrize("sql", ALLOWED)
def test_allows(sql: str) -> None:
    result = check(sql)
    assert result.sql.upper().startswith(("SELECT", "WITH"))
    assert "LIMIT" in result.sql


def test_reports_tables_and_checks() -> None:
    result = check("SELECT c.name FROM customers c JOIN orders o ON o.customer_id = c.id")
    assert result.tables == ["customers", "orders"]
    assert "no_write_or_lock_operations" in result.checks
    assert "columns_resolve" in result.checks
    assert result.warnings == []


# --- row limit ------------------------------------------------------------------------------


def test_adds_limit_when_missing() -> None:
    assert check("SELECT name FROM customers", max_rows=50).sql.endswith("LIMIT 50")


def test_keeps_smaller_limit() -> None:
    result = check("SELECT name FROM customers LIMIT 5", max_rows=50)
    assert result.sql.endswith("LIMIT 5")
    assert result.limit_applied == 5


def test_caps_larger_limit() -> None:
    result = check("SELECT name FROM customers LIMIT 100000", max_rows=50)
    assert result.sql.endswith("LIMIT 50")
    assert "100000" not in result.sql


def test_wraps_computed_limit() -> None:
    result = check("SELECT name FROM customers LIMIT (SELECT 1000000)", max_rows=50)
    assert result.sql.rstrip().endswith("LIMIT 50")
    assert "AS guarded" in result.sql


def test_limits_set_operations() -> None:
    result = check("SELECT name FROM customers UNION ALL SELECT status FROM orders", max_rows=7)
    assert result.sql.endswith("LIMIT 7")


# --- soft signals ---------------------------------------------------------------------------


def test_unknown_column_is_a_warning_not_a_block() -> None:
    result = check("SELECT nickname FROM customers")
    assert result.warnings
    assert "columns_resolve" not in result.checks


def test_cte_named_like_a_real_table_is_fine() -> None:
    result = check("WITH orders AS (SELECT id FROM customers) SELECT id FROM orders")
    assert result.tables == ["customers"]


def test_violation_reports_checks_that_passed() -> None:
    with pytest.raises(GuardrailViolation) as exc:
        check("SELECT pg_sleep(1)")
    report = exc.value.report()
    assert not report.passed
    assert "root_is_select" in report.checks
    assert report.violation_code == "forbidden_function"
