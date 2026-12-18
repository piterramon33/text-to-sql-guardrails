"""End-to-end API flow with a fake model and fake databases (no network, no Postgres)."""

import pytest
from fastapi.testclient import TestClient

from t2sql.api import create_app
from tests.conftest import FakeExecutor, FakeGenerator, gen


def client_for(pipeline) -> TestClient:
    return TestClient(create_app(pipeline))


def test_high_confidence_runs_and_returns_sql(make_pipeline) -> None:
    target = FakeExecutor("target")
    p = make_pipeline(FakeGenerator(gen("SELECT id, country FROM customers")), target=target)
    with client_for(p) as c:
        body = c.post("/query", json={"question": "where are customers from?"}).json()

    assert body["status"] == "executed"
    assert body["generated_sql"] == "SELECT id, country FROM customers"
    assert body["executed_sql"].endswith("LIMIT 100")
    assert body["result"]["rows"] == [[1, "AR"]]
    assert body["guardrails"]["passed"] is True
    assert body["sandbox"]["ran"] is True
    assert body["confidence"]["score"] >= 0.7
    assert target.ran == [body["executed_sql"]]  # what ran is exactly what we returned


def test_destructive_sql_is_rejected_before_any_database(make_pipeline) -> None:
    sandbox, target = FakeExecutor("sandbox"), FakeExecutor("target")
    p = make_pipeline(FakeGenerator(gen("DELETE FROM orders")), sandbox, target)
    with client_for(p) as c:
        body = c.post("/query", json={"question": "delete all orders"}).json()

    assert body["status"] == "rejected"
    assert body["guardrails"]["violation_code"] == "not_a_select"
    assert sandbox.ran == [] and target.ran == []


def test_unanswerable(make_pipeline) -> None:
    p = make_pipeline(FakeGenerator(gen(None, reason="No salary data in this schema.")))
    with client_for(p) as c:
        body = c.post("/query", json={"question": "what is the CEO's salary?"}).json()
    assert body["status"] == "unanswerable"
    assert body["message"] == "No salary data in this schema."


def test_low_confidence_waits_for_confirmation(make_pipeline) -> None:
    target = FakeExecutor("target")
    p = make_pipeline(
        FakeGenerator(gen("SELECT id, country FROM customers", 0.55, ["'recent' = 30 days"])),
        target=target,
    )
    with client_for(p) as c:
        first = c.post("/query", json={"question": "recent customers?"}).json()
        assert first["status"] == "needs_confirmation"
        assert first["confirmation_token"]
        assert first["executed_sql"]  # user can review the SQL before confirming
        assert "result" not in first
        assert target.ran == []

        second = c.post("/query/confirm", json={"token": first["confirmation_token"]}).json()
        assert second["status"] == "executed"
        assert second["executed_sql"] == first["executed_sql"]
        assert target.ran == [first["executed_sql"]]

        # single use
        again = c.post("/query/confirm", json={"token": first["confirmation_token"]})
        assert again.status_code == 404


def test_confirm_with_unknown_token(make_pipeline) -> None:
    with client_for(make_pipeline(FakeGenerator())) as c:
        assert c.post("/query/confirm", json={"token": "nope"}).status_code == 404


def test_sandbox_error_triggers_one_repair(make_pipeline) -> None:
    sandbox = FakeExecutor(
        "sandbox",
        fail_when=lambda sql: 'column "nickname" does not exist' if "nickname" in sql else None,
    )
    generator = FakeGenerator(
        gen("SELECT nickname FROM customers"), gen("SELECT name FROM customers", 0.95)
    )
    p = make_pipeline(generator, sandbox=sandbox)
    with client_for(p) as c:
        body = c.post("/query", json={"question": "customer names"}).json()

    assert generator.feedback[0] is None
    assert "nickname" in generator.feedback[1]
    assert body["sandbox"]["repairs"] == 1
    assert body["generated_sql"] == "SELECT name FROM customers"
    # 0.95 - 0.15 repair penalty -> still above 0.7
    assert body["status"] == "executed"


def test_gives_up_after_max_repairs(make_pipeline) -> None:
    sandbox = FakeExecutor("sandbox", fail_when=lambda sql: "boom")
    generator = FakeGenerator(gen("SELECT name FROM customers"), gen("SELECT id FROM customers"))
    with client_for(make_pipeline(generator, sandbox=sandbox)) as c:
        body = c.post("/query", json={"question": "customer names?"}).json()
    assert body["status"] == "error"
    assert body["sandbox"]["error"] == "boom"


def test_parse_error_triggers_one_repair(make_pipeline) -> None:
    # `or` is a reserved word, so it can't be a table alias (Haiku wrote this in an eval run).
    broken = "SELECT c.name FROM customers AS c JOIN orders AS or ON or.customer_id = c.id"
    fixed = "SELECT c.name FROM customers AS c JOIN orders AS o ON o.customer_id = c.id"
    generator = FakeGenerator(gen(broken), gen(fixed, 0.95))
    sandbox = FakeExecutor("sandbox")
    with client_for(make_pipeline(generator, sandbox=sandbox)) as c:
        body = c.post("/query", json={"question": "customers with orders"}).json()

    assert "Error from the SQL parser" in generator.feedback[1]
    assert broken in generator.feedback[1]
    assert "\x1b[" not in generator.feedback[1]  # no terminal colour codes sent to the model
    assert sandbox.ran == [body["executed_sql"]]  # only the fixed query reached the sandbox
    assert body["sandbox"]["repairs"] == 1
    assert body["sandbox"]["repaired_errors"][0].startswith("Error from the SQL parser")
    assert body["generated_sql"] == fixed
    assert body["confidence"]["score"] == pytest.approx(0.80)  # 0.95 - 0.15 repair penalty
    assert body["status"] == "executed"
    assert "message" not in body  # the first round's rejection doesn't leak into the answer
    assert body["guardrails"]["passed"] is True


def test_rejection_after_sandbox_repair_reports_no_stale_sql(make_pipeline) -> None:
    sandbox = FakeExecutor(
        "sandbox",
        fail_when=lambda sql: 'column "nickname" does not exist' if "nickname" in sql else None,
    )
    generator = FakeGenerator(gen("SELECT nickname FROM customers"), gen("SELECT * FROM payroll"))
    with client_for(make_pipeline(generator, sandbox=sandbox)) as c:
        body = c.post("/query", json={"question": "customer names"}).json()

    assert body["status"] == "rejected"
    assert body["guardrails"]["violation_code"] == "unknown_table"
    assert "executed_sql" not in body  # not the first round's SQL, which never ran either


def test_parse_error_gives_up_after_one_repair(make_pipeline) -> None:
    generator = FakeGenerator(gen("SELEC name FROM customers"), gen("SELECT FROM WHERE"))
    sandbox = FakeExecutor("sandbox")
    with client_for(make_pipeline(generator, sandbox=sandbox)) as c:
        body = c.post("/query", json={"question": "customer names"}).json()

    assert len(generator.feedback) == 2
    assert body["status"] == "rejected"
    assert body["guardrails"]["violation_code"] == "parse_error"
    assert body["sandbox"]["repairs"] == 1
    assert sandbox.ran == []


def test_parse_and_sandbox_errors_share_one_repair_budget(make_pipeline) -> None:
    sandbox = FakeExecutor(
        "sandbox",
        fail_when=lambda sql: 'column "nickname" does not exist' if "nickname" in sql else None,
    )
    generator = FakeGenerator(
        gen("SELEC name FROM customers"), gen("SELECT nickname FROM customers")
    )
    with client_for(make_pipeline(generator, sandbox=sandbox)) as c:
        body = c.post("/query", json={"question": "customer names"}).json()

    assert len(generator.feedback) == 2  # no third call: the parse repair used the budget
    assert body["status"] == "error"
    assert body["sandbox"]["repairs"] == 1


@pytest.mark.parametrize(
    ("sql", "code"),
    [
        ("DELETE FROM orders", "not_a_select"),
        (
            "WITH gone AS (DELETE FROM orders RETURNING id) SELECT count(*) FROM gone",
            "forbidden_operation",
        ),
        ("SELECT * FROM payroll", "unknown_table"),
        ("SELECT 1; SELECT 2", "multiple_statements"),
        ("SELECT pg_sleep(10)", "forbidden_function"),
    ],
)
def test_safety_blocks_never_get_a_repair(make_pipeline, sql, code) -> None:
    generator = FakeGenerator(gen(sql), gen("SELECT name FROM customers"))
    sandbox = FakeExecutor("sandbox")
    with client_for(make_pipeline(generator, sandbox=sandbox)) as c:
        body = c.post("/query", json={"question": "anything"}).json()

    assert body["status"] == "rejected"
    assert body["guardrails"]["violation_code"] == code
    assert generator.feedback == [None]  # the model was asked once, never to try again
    assert sandbox.ran == []


def test_only_parse_errors_are_repairable() -> None:
    # Adding a code here lets the model retry past that check: keep this list deliberate.
    from t2sql.guardrails import REPAIRABLE_VIOLATIONS

    assert frozenset({"parse_error"}) == REPAIRABLE_VIOLATIONS


def test_expensive_plan_is_rejected(make_pipeline, settings) -> None:
    target = FakeExecutor("target", plan_cost=settings.max_plan_cost * 10)
    p = make_pipeline(FakeGenerator(gen("SELECT name FROM customers")), target=target)
    with client_for(p) as c:
        body = c.post("/query", json={"question": "everything"}).json()
    assert body["status"] == "rejected"
    assert body["guardrails"]["violation_code"] == "plan_too_expensive"
    assert target.ran == []


def test_validate_endpoint_never_executes(make_pipeline) -> None:
    sandbox, target = FakeExecutor("sandbox"), FakeExecutor("target")
    with client_for(make_pipeline(FakeGenerator(), sandbox, target)) as c:
        ok = c.post("/validate", json={"sql": "SELECT name FROM customers"}).json()
        bad = c.post("/validate", json={"sql": "DELETE FROM orders"}).json()
    assert ok["passed"] is True and ok["tables"] == ["customers"]
    assert bad["passed"] is False and bad["violation_code"] == "not_a_select"
    assert sandbox.ran == [] and target.ran == []


def test_schema_endpoint(make_pipeline) -> None:
    with client_for(make_pipeline(FakeGenerator())) as c:
        assert c.get("/schema").json()["tables"] == ["customers", "orders"]
        assert c.get("/health").json() == {"status": "ok"}
