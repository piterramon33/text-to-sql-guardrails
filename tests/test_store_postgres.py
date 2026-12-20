"""The Postgres confirmation store against a real database (docker compose up db, or CI)."""

from __future__ import annotations

import os
import threading
import time

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, OperationalError

from t2sql.store import PostgresPendingStore, _token_hash
from tests.conftest import database_unreachable
from tests.test_store import sample

STORE_URL = os.getenv(
    "T2SQL_TEST_STORE_URL",
    "postgresql+psycopg://t2sql_app:app_dev_only@localhost:55432/t2sql_app",
)
READER_URL = os.getenv(
    "T2SQL_TEST_DATABASE_URL",
    "postgresql+psycopg://t2sql_reader:reader_dev_only@localhost:55432/shop_sandbox",
)

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def store() -> PostgresPendingStore:
    s = PostgresPendingStore.from_url(STORE_URL, ttl_seconds=60)
    try:
        with s.engine.connect():
            pass
    except OperationalError:
        database_unreachable("The t2sql_app database")
    return s


def test_round_trip_and_single_use(store) -> None:
    item = sample()
    token = store.put(item)
    assert item.expires_at.tzinfo is not None  # set from the database clock

    back = store.pop(token)
    assert back is not None
    assert back.question == item.question
    assert back.validated == item.validated
    assert back.generation == item.generation
    assert back.sandbox == item.sandbox
    assert back.confidence == item.confidence
    assert store.pop(token) is None


def test_unknown_token_returns_none(store) -> None:
    assert store.pop("not-a-real-token") is None


def test_only_the_owner_can_confirm(store) -> None:
    item = sample()
    item.owner = "alice"
    token = store.put(item)
    assert store.pop(token, "bob") is None
    assert store.pop(token) is None
    back = store.pop(token, "alice")  # the failed attempts did not use it up
    assert back is not None
    assert back.owner == "alice"


def test_only_the_hash_of_the_token_is_stored(store) -> None:
    token = store.put(sample())
    try:
        with store.engine.connect() as conn:
            rows = conn.execute(
                text("SELECT token_hash, payload::text FROM pending_confirmations")
            ).all()
        assert any(bytes(h) == _token_hash(token) for h, _ in rows)
        assert not any(token in payload for _, payload in rows)
    finally:
        store.pop(token)


def test_expired_tokens_cannot_be_confirmed(store) -> None:
    short = PostgresPendingStore(store.engine, ttl_seconds=1)
    token = short.put(sample())
    time.sleep(1.5)
    assert short.pop(token) is None
    short.put(sample())  # each save also deletes expired rows
    with store.engine.connect() as conn:
        left = conn.execute(
            text("SELECT count(*) FROM pending_confirmations WHERE token_hash = :h"),
            {"h": _token_hash(token)},
        ).scalar_one()
    assert left == 0


def test_concurrent_confirms_of_one_token_run_it_once(store) -> None:
    token = store.put(sample())
    workers = 8
    barrier = threading.Barrier(workers)
    results: list[object] = []
    lock = threading.Lock()

    def confirm() -> None:
        barrier.wait()
        got = store.pop(token)
        with lock:
            results.append(got)

    threads = [threading.Thread(target=confirm) for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert len(results) == workers
    assert sum(r is not None for r in results) == 1


def test_store_role_cannot_change_rows_or_tables(store) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        with store.engine.begin() as conn:
            conn.execute(text("UPDATE pending_confirmations SET payload = '{}'::jsonb"))
    with pytest.raises(DBAPIError, match="permission denied"):
        with store.engine.begin() as conn:
            conn.execute(text("CREATE TABLE sneaky (id int)"))


def test_store_role_cannot_reach_the_shop_data(store) -> None:
    shop = make_url(STORE_URL).set(database=make_url(READER_URL).database)
    with pytest.raises(OperationalError, match="permission denied"):
        with create_engine(shop).connect():
            pass


def test_read_only_role_cannot_reach_pending_confirmations(store) -> None:
    app_db = make_url(READER_URL).set(database=make_url(STORE_URL).database)
    with pytest.raises(OperationalError, match="permission denied"):
        with create_engine(app_db).connect():
            pass
