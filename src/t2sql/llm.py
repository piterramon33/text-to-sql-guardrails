"""Turn a question plus the schema into SQL with Claude, using structured outputs."""

from __future__ import annotations

import json
from typing import Protocol

import anthropic

from t2sql.models import Generation

SYSTEM_PROMPT = """\
You translate questions about a PostgreSQL database into a single read-only SQL query.

Rules:
- Write exactly one PostgreSQL SELECT statement (CTEs are fine). Never write INSERT, UPDATE, \
DELETE, DDL, locking clauses, or calls to administrative pg_* functions.
- Use only the tables and columns in the schema below. Do not guess names that are not there.
- Prefer explicit JOIN ... ON, readable aliases, and ORDER BY when the question implies ranking.
- If the question asks for a top-N or a sample, include a LIMIT. A safety LIMIT is added anyway.
- If the question cannot be answered from this schema, or asks to change data, set "sql" to \
null and explain why in "unanswerable_reason".
- "confidence" is your honest probability (0 to 1) that the query returns what the user means. \
Lower it when the question is ambiguous, and list each interpretation you chose in "assumptions".

The schema follows. Comments after "--" describe what values mean.
"""

GENERATION_SCHEMA = {
    "type": "object",
    "properties": {
        "sql": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "confidence": {"type": "number"},
        "explanation": {"type": "string"},
        "assumptions": {"type": "array", "items": {"type": "string"}},
        "unanswerable_reason": {"anyOf": [{"type": "string"}, {"type": "null"}]},
    },
    "required": ["sql", "confidence", "explanation", "assumptions", "unanswerable_reason"],
    "additionalProperties": False,
}


class GenerationError(Exception):
    pass


class SQLGenerator(Protocol):
    def generate(self, question: str, schema_ddl: str, feedback: str | None = None) -> Generation:
        """Return SQL for the question. ``feedback`` carries a previous attempt's parser or DB
        error."""
        ...


class ClaudeSQLGenerator:
    def __init__(
        self,
        client: anthropic.Anthropic | None = None,
        *,
        api_key: str | None = None,
        model: str = "claude-opus-5-5",
        effort: str = "medium",
        use_refusal_fallback: bool = True,
    ) -> None:
        self._client = client
        self._api_key = api_key
        self.model = model
        self.effort = effort
        self.use_refusal_fallback = use_refusal_fallback

    @property
    def client(self) -> anthropic.Anthropic:
        # Created on first use so the API can start (and serve /schema) without credentials.
        if self._client is None:
            self._client = (
                anthropic.Anthropic(api_key=self._api_key)
                if self._api_key
                else (anthropic.Anthropic())
            )
        return self._client

    def generate(self, question: str, schema_ddl: str, feedback: str | None = None) -> Generation:
        content = f"Question: {question}"
        if feedback:
            content += (
                "\n\nYour previous attempt failed. It was either rejected by the SQL parser or "
                f"failed on a sandbox copy of the database:\n{feedback}\nReturn a corrected query."
            )

        kwargs: dict = {
            "model": self.model,
            "max_tokens": 16_000,
            "thinking": {"type": "adaptive"},
            "output_config": {
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": GENERATION_SCHEMA},
            },
            # Stable prefix first (rules + schema) so it can be cached; the question goes last.
            "system": [
                {"type": "text", "text": SYSTEM_PROMPT},
                {"type": "text", "text": schema_ddl, "cache_control": {"type": "ephemeral"}},
            ],
            "messages": [{"role": "user", "content": content}],
        }

        try:
            if self.use_refusal_fallback:
                response = self.client.beta.messages.create(
                    **kwargs, betas=["server-side-fallback-2026-07-01"], fallbacks="default"
                )
            else:
                response = self.client.messages.create(**kwargs)
        except anthropic.APIConnectionError as e:
            raise GenerationError(f"Could not reach the Claude API: {e}") from e
        except anthropic.RateLimitError as e:
            raise GenerationError("Claude API rate limit hit; retry shortly.") from e
        except anthropic.APIStatusError as e:
            raise GenerationError(f"Claude API error {e.status_code}: {e.message}") from e
        except Exception as e:  # e.g. no credentials configured; never surface as a 500
            raise GenerationError(f"Claude request failed: {e}") from e

        if response.stop_reason == "refusal":
            raise GenerationError("The model declined to answer this question.")
        if response.stop_reason == "max_tokens":
            raise GenerationError("The model ran out of output tokens before finishing.")

        text = next((b.text for b in response.content if b.type == "text"), None)
        if text is None:
            raise GenerationError("The model returned no text output.")
        try:
            gen = Generation.model_validate(json.loads(text))
        except (json.JSONDecodeError, ValueError) as e:
            raise GenerationError(f"Model output did not match the schema: {e}") from e
        gen.confidence = min(max(gen.confidence, 0.0), 1.0)
        return gen
