"""Confirmation stores without a database: serialisation, single use, and failing closed."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from t2sql.api import create_app
from t2sql.guardrails import ValidatedSQL
from t2sql.models import Confidence, SandboxReport
from t2sql.store import PendingQuery, PendingStore, StoreError, _token_hash
from tests.conftest import FakeExecutor, FakeGenerator, gen

LOW = ("SELECT id, country FROM customers", 0.55, ["'recent' means the last 30 days"])


def sample() -> PendingQuery:
    return PendingQuery(
        question="recent customers?",
        generation=gen(*LOW),
        validated=ValidatedSQL(
            sql="SELECT id, country FROM customers LIMIT 100",
            tables=["customers"],
            limit_applied=100,
            checks=["size", "root_is_select"],
            warnings=["a warning"],
        ),
        sandbox=SandboxReport(ran=True, database="sandbox", row_count=1, repaired_errors=["x"]),
        confidence=Confidence(score=0.5, model_score=0.55, threshold=0.7, reasons=["r"]),
        expires_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


class JsonStore:
    """Holds items only as the JSON the Postgres store writes, to test that round trip."""

    def __init__(self) -> None:
        self.rows: dict[bytes, tuple[str, datetime]] = {}

    def put(self, item: PendingQuery) -> str:
        token = f"token-{len(self.rows)}"
        item.expires_at = datetime(2030, 1, 1, tzinfo=UTC)
        self.rows[_token_hash(token, item.owner)] = (item.to_json(), item.expires_at)
        return token

    def pop(self, token: str, owner: str | None = None) -> PendingQuery | None:
        row = self.rows.pop(_token_hash(token, owner), None)
        return PendingQuery.from_payload(json.loads(row[0]), row[1], owner) if row else None


class BrokenStore:
    def put(self, item: PendingQuery) -> str:
        raise StoreError("The confirmation store is unavailable.")

    def pop(self, token: str, owner: str | None = None) -> PendingQuery | None:
        raise StoreError("The confirmation store is unavailable.")


def test_pending_query_survives_a_json_round_trip() -> None:
    item = sample()
    back = PendingQuery.from_payload(json.loads(item.to_json()), item.expires_at)
    assert back == item


def test_token_hash_is_fixed_length_and_hides_the_token() -> None:
    token = "abc-token"
    assert _token_hash(token) == _token_hash(token)
    assert len(_token_hash(token)) == 32
    assert token.encode() not in _token_hash(token)
    assert _token_hash(token) != _token_hash("abc-tokeN")
    assert len({_token_hash(token, owner) for owner in (None, "alice", "bob")}) == 3


def test_memory_store_tokens_are_single_use() -> None:
    store = PendingStore(ttl_seconds=60)
    token = store.put(sample())
    assert store.pop(token) is not None
    assert store.pop(token) is None


def test_memory_store_forgets_expired_items(monkeypatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr("t2sql.store.time.monotonic", lambda: clock[0])
    store = PendingStore(ttl_seconds=10)
    token = store.put(sample())
    clock[0] += 11
    assert store.pop(token) is None


def test_confirm_answers_the_same_from_either_store(make_pipeline) -> None:
    def run(store) -> tuple[dict, dict, list[str]]:
        target = FakeExecutor("target")
        p = make_pipeline(FakeGenerator(gen(*LOW)), target=target, store=store)
        with TestClient(create_app(p)) as c:
            first = c.post("/query", json={"question": "recent customers?"}).json()
            second = c.post("/query/confirm", json={"token": first["confirmation_token"]})
        return first, second.json(), target.ran

    memory_first, memory, memory_ran = run(PendingStore())
    json_first, from_json, json_ran = run(JsonStore())
    assert memory_first["status"] == json_first["status"] == "needs_confirmation"
    for body in (memory, from_json):
        body["result"].pop("duration_ms")
    assert from_json == memory
    assert from_json["status"] == "executed"
    assert json_ran == memory_ran == [memory["executed_sql"]]


def test_store_failure_on_save_means_nothing_runs(make_pipeline) -> None:
    target = FakeExecutor("target")
    p = make_pipeline(FakeGenerator(gen(*LOW)), target=target, store=BrokenStore())
    with TestClient(create_app(p)) as c:
        body = c.post("/query", json={"question": "recent customers?"}).json()

    assert body["status"] == "error"
    assert "not run" in body["message"]
    assert "confirmation_token" not in body
    assert target.ran == []


def test_store_failure_on_confirm_returns_503_and_runs_nothing(make_pipeline) -> None:
    target = FakeExecutor("target")
    p = make_pipeline(FakeGenerator(), target=target, store=BrokenStore())
    with TestClient(create_app(p)) as c:
        resp = c.post("/query/confirm", json={"token": "anything"})

    assert resp.status_code == 503
    assert "Nothing was run" in resp.json()["detail"]
    assert target.ran == []


def test_tampered_stored_sql_is_rejected_on_confirm(make_pipeline) -> None:
    store = JsonStore()
    target = FakeExecutor("target")
    p = make_pipeline(FakeGenerator(gen(*LOW)), target=target, store=store)
    with TestClient(create_app(p)) as c:
        first = c.post("/query", json={"question": "recent customers?"}).json()
        assert first["status"] == "needs_confirmation"
        token = first["confirmation_token"]
        # Someone with write access to the store swaps the SQL for a write.
        key = _token_hash(token)
        payload = json.loads(store.rows[key][0])
        payload["validated"]["sql"] = "DELETE FROM customers"
        store.rows[key] = (json.dumps(payload), store.rows[key][1])
        body = c.post("/query/confirm", json={"token": token}).json()

    assert body["status"] == "rejected"
    assert target.ran == []


@pytest.mark.parametrize("ttl", [0, -5])
def test_confirmation_ttl_must_be_positive(ttl) -> None:
    from pydantic import ValidationError

    from t2sql.config import Settings

    with pytest.raises(ValidationError):
        Settings(confirmation_ttl_seconds=ttl)
