"""API keys: parsing, which endpoints need one, and who may confirm a query."""

from __future__ import annotations

import io
import json
import logging
import urllib.error

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from t2sql import cli
from t2sql.api import create_app
from t2sql.auth import find_caller, parse_api_keys
from t2sql.config import Settings
from t2sql.store import PendingStore
from tests.conftest import FakeExecutor, FakeGenerator, gen
from tests.test_store import LOW, JsonStore

ALICE = "alice-test-key-0123456789"
BOB = "bob-test-key-0123456789"
KEYS = f"alice:{ALICE},bob:{BOB}"
QUESTION = {"question": "recent customers?"}


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


@pytest.fixture
def with_keys(settings):
    """Configure both keys; make_pipeline shares this settings object."""
    settings.api_keys = SecretStr(KEYS)


# -- parsing ----------------------------------------------------------------------------------


def test_keys_are_parsed_to_digests() -> None:
    keys = parse_api_keys(f" alice:{ALICE} , bob:{BOB} ")
    assert list(keys) == ["alice", "bob"]
    assert ALICE.encode() not in keys["alice"]
    assert find_caller(keys, ALICE) == "alice"
    assert find_caller(keys, BOB) == "bob"
    assert find_caller(keys, ALICE[:-1]) is None
    assert find_caller(keys, f"alice:{ALICE}") is None
    assert find_caller(keys, "clé") is None


def test_key_may_contain_a_colon() -> None:
    assert find_caller(parse_api_keys(f"alice:a:{ALICE}"), f"a:{ALICE}") == "alice"


@pytest.mark.parametrize("raw", ["", "   "])
def test_blank_means_no_keys(raw, monkeypatch) -> None:
    # docker-compose passes an empty string when the variable is unset.
    monkeypatch.setenv("T2SQL_API_KEYS", raw)
    assert Settings(_env_file=None).api_key_digests() == {}


def test_keys_are_read_from_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("T2SQL_API_KEYS", KEYS)
    assert list(Settings(_env_file=None).api_key_digests()) == ["alice", "bob"]


@pytest.mark.parametrize(
    "raw",
    [
        ALICE,  # no name: the whole entry is the key
        f":{ALICE}",
        f"al ice:{ALICE}",
        "alice:",
        "alice:tooshort",
        f"alice:{ALICE} {ALICE}",
        f"alice:{ALICE}é",
        f"alice:{ALICE},",
        ",",
        f"alice:{ALICE},alice:{BOB}",
        f"alice:{ALICE},bob:{ALICE}",
    ],
)
def test_malformed_keys_stop_startup_without_printing_them(raw, monkeypatch) -> None:
    monkeypatch.setenv("T2SQL_API_KEYS", raw)
    with pytest.raises(ValidationError) as e:
        Settings(_env_file=None)
    assert "entry" in str(e.value)
    for secret in (ALICE, BOB, "tooshort"):
        assert secret not in str(e.value)


def test_settings_repr_hides_keys() -> None:
    assert ALICE not in repr(Settings(_env_file=None, api_keys=KEYS))


# -- endpoints --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "headers",
    [
        {},
        bearer("wrong-key-0123456789-abc"),
        {"Authorization": ALICE},
        {"Authorization": f"Basic {ALICE}"},
        {"X-API-Key": ALICE},
    ],
)
def test_every_endpoint_but_health_needs_a_key(with_keys, make_pipeline, headers) -> None:
    target, generator = FakeExecutor("target"), FakeGenerator()
    with TestClient(create_app(make_pipeline(generator, target=target))) as c:
        checked = []
        # Taken from the app itself, so an endpoint added later is checked too.
        for path, methods in c.app.openapi()["paths"].items():
            if path == "/health":
                continue
            for method in methods:
                # An empty body: the key must be checked before the input (401, not 422).
                resp = c.request(method, path, json={}, headers=headers)
                assert resp.status_code == 401, (method, path)
                assert resp.headers["WWW-Authenticate"] == "Bearer"
                checked.append(path)
        assert {"/query", "/query/confirm", "/schema", "/validate"} <= set(checked)
        assert c.get("/health", headers=headers).status_code == 200
    assert generator.feedback == []  # the model was never called
    assert target.ran == []


def test_valid_key_is_accepted_and_only_its_name_is_logged(
    with_keys, make_pipeline, caplog
) -> None:
    p = make_pipeline(FakeGenerator(gen("SELECT id, country FROM customers")))
    with caplog.at_level(logging.INFO), TestClient(create_app(p)) as c:
        assert c.get("/schema", headers=bearer(ALICE)).status_code == 200
        resp = c.post("/query", json=QUESTION, headers=bearer(ALICE))
    assert resp.json()["status"] == "executed"
    audit = [json.loads(r.message) for r in caplog.records if r.name == "t2sql.audit"]
    assert [a["caller"] for a in audit] == ["alice"]
    assert ALICE not in caplog.text
    assert "T2SQL_API_KEYS is not set" not in caplog.text


def test_without_keys_the_api_is_open_and_warns(make_pipeline, caplog) -> None:
    p = make_pipeline(FakeGenerator(gen("SELECT id, country FROM customers")))
    with caplog.at_level(logging.WARNING), TestClient(create_app(p)) as c:
        assert c.post("/query", json=QUESTION).json()["status"] == "executed"
    assert "T2SQL_API_KEYS is not set" in caplog.text


# -- confirming -------------------------------------------------------------------------------


@pytest.mark.parametrize("store_type", [PendingStore, JsonStore])
def test_only_the_key_that_asked_can_confirm(with_keys, make_pipeline, store_type) -> None:
    target = FakeExecutor("target")
    p = make_pipeline(FakeGenerator(gen(*LOW)), target=target, store=store_type())
    with TestClient(create_app(p)) as c:
        first = c.post("/query", json=QUESTION, headers=bearer(ALICE)).json()
        assert first["status"] == "needs_confirmation"
        token = {"token": first["confirmation_token"]}

        stolen = c.post("/query/confirm", json=token, headers=bearer(BOB))
        unknown = c.post("/query/confirm", json={"token": "nope"}, headers=bearer(BOB))
        assert stolen.status_code == unknown.status_code == 404
        assert stolen.json() == unknown.json()  # Bob can't tell that the token exists
        assert target.ran == []

        # Bob's attempt did not use the token up.
        mine = c.post("/query/confirm", json=token, headers=bearer(ALICE))
        assert mine.json()["status"] == "executed"
        assert len(target.ran) == 1
        assert c.post("/query/confirm", json=token, headers=bearer(ALICE)).status_code == 404


# -- command line -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"), [(f" {ALICE}\n", f"Bearer {ALICE}"), ("", None), (None, None)]
)
def test_cli_sends_the_key_but_not_to_a_redirect(monkeypatch, value, expected) -> None:
    if value is None:
        monkeypatch.delenv("T2SQL_CLIENT_KEY", raising=False)
    else:
        monkeypatch.setenv("T2SQL_CLIENT_KEY", value)
    sent = []

    def urlopen(req, timeout):
        sent.append(req)
        return io.BytesIO(b"{}")

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    cli.post("http://localhost:8000", "/query", {})
    assert sent[0].get_header("Authorization") == expected
    assert "Authorization" not in sent[0].headers  # the ones urllib copies to a redirect


def test_cli_explains_a_401(monkeypatch) -> None:
    def urlopen(req, timeout):
        body = io.BytesIO(b'{"detail": "Missing or unknown API key."}')
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, body)

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    with pytest.raises(SystemExit, match="401.*T2SQL_CLIENT_KEY"):
        cli.post("http://localhost:8000", "/query", {})
