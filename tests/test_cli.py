"""t2sql-ask formatting and the confirm prompt, against the real app with fakes behind it."""

import pytest
from fastapi.testclient import TestClient

from t2sql import cli
from t2sql.api import create_app
from tests.conftest import FakeExecutor, FakeGenerator, gen


@pytest.fixture
def wire(monkeypatch):
    """Route cli.post through a TestClient instead of the network."""

    def attach(pipeline):
        client = TestClient(create_app(pipeline))
        client.__enter__()
        monkeypatch.setattr(
            cli, "post", lambda url, path, body: client.post(path, json=body).json()
        )
        return client

    return attach


def text_of(capsys) -> str:
    return capsys.readouterr().out


def test_executed_answer_shows_sql_and_rows(make_pipeline, wire, capsys) -> None:
    wire(make_pipeline(FakeGenerator(gen("SELECT id, country FROM customers"))))
    cli.main(["where are customers?"])
    out = text_of(capsys)
    assert "status      executed" in out
    assert "LIMIT 100" in out
    assert "AR" in out and "result      1 rows" in out


def test_low_confidence_prompts_and_confirms(make_pipeline, wire, capsys, monkeypatch) -> None:
    target = FakeExecutor("target")
    wire(
        make_pipeline(
            FakeGenerator(gen("SELECT id FROM customers", 0.5, ["a guess"])), target=target
        )
    )
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    cli.main(["vague question"])
    out = text_of(capsys)
    assert "needs_confirmation" in out and "assumption  a guess" in out
    assert out.count("status      executed") == 1
    assert len(target.ran) == 1


def test_low_confidence_declined_runs_nothing(make_pipeline, wire, capsys, monkeypatch) -> None:
    target = FakeExecutor("target")
    wire(make_pipeline(FakeGenerator(gen("SELECT id FROM customers", 0.5)), target=target))
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    cli.main(["vague question"])
    assert target.ran == []


def test_check_mode(make_pipeline, wire, capsys) -> None:
    wire(make_pipeline(FakeGenerator()))
    cli.main(["--check", "WITH x AS (DELETE FROM orders RETURNING id) SELECT * FROM x"])
    assert "✘ forbidden_operation" in text_of(capsys)
