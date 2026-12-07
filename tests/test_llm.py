"""ClaudeSQLGenerator against a stub client: request shape and response handling (no network)."""

import json
from types import SimpleNamespace

import pytest

from t2sql.llm import ClaudeSQLGenerator, GenerationError

GOOD = {
    "sql": "SELECT name FROM customers",
    "confidence": 1.4,
    "explanation": "Lists names.",
    "assumptions": [],
    "unanswerable_reason": None,
}


class StubMessages:
    def __init__(self, response=None, error: Exception | None = None) -> None:
        self.response, self.error, self.calls = response, error, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response


def response(text: str | None, stop_reason: str = "end_turn"):
    content = [SimpleNamespace(type="thinking", thinking="")]
    if text is not None:
        content.append(SimpleNamespace(type="text", text=text))
    return SimpleNamespace(stop_reason=stop_reason, content=content)


def generator(resp=None, error=None, **kw):
    beta, plain = StubMessages(resp, error), StubMessages(resp, error)
    client = SimpleNamespace(beta=SimpleNamespace(messages=beta), messages=plain)
    return ClaudeSQLGenerator(client, **kw), beta, plain


def test_request_shape_and_parsing() -> None:
    gen, beta, plain = generator(response(json.dumps(GOOD)))
    out = gen.generate("names?", "TABLE customers", feedback="column x does not exist")

    assert out.sql == "SELECT name FROM customers"
    assert out.confidence == 1.0  # clamped
    assert plain.calls == []
    call = beta.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["fallbacks"] == "default"
    assert call["thinking"] == {"type": "adaptive"}
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert "temperature" not in call and "tool_choice" not in call
    # stable prefix (rules, then schema with a cache breakpoint), question last
    assert call["system"][1] == {
        "type": "text",
        "text": "TABLE customers",
        "cache_control": {"type": "ephemeral"},
    }
    assert "names?" in call["messages"][0]["content"]
    assert "column x does not exist" in call["messages"][0]["content"]


def test_without_fallback_uses_plain_endpoint() -> None:
    gen, beta, plain = generator(response(json.dumps(GOOD)), use_refusal_fallback=False)
    gen.generate("names?", "TABLE customers")
    assert beta.calls == [] and "fallbacks" not in plain.calls[0]


@pytest.mark.parametrize(
    ("resp", "match"),
    [
        (response(None, "refusal"), "declined"),
        (response('{"sql": "SELE', "max_tokens"), "ran out"),
        (response("not json"), "did not match"),
        (response(json.dumps({**GOOD, "extra": 1})), "did not match"),
        (response(None), "no text"),
    ],
)
def test_bad_responses_raise_generation_error(resp, match) -> None:
    gen, _, _ = generator(resp)
    with pytest.raises(GenerationError, match=match):
        gen.generate("q?", "schema")


def test_any_client_failure_becomes_generation_error() -> None:
    gen, _, _ = generator(error=TypeError("Could not resolve authentication method"))
    with pytest.raises(GenerationError, match="authentication"):
        gen.generate("q?", "schema")
