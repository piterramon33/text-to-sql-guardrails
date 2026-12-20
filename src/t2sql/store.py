"""Server-side store for low-confidence queries awaiting user confirmation.

The confirm endpoint only accepts a token, never SQL, so it cannot be used to run arbitrary
queries. Two stores share one interface:

* ``PendingStore`` keeps items in memory, in one process. It is the default, for tests and demos.
* ``PostgresPendingStore`` keeps them in a table, so they survive a restart and work across
  several worker processes. It lives in its own database, with its own role (see db/app.sql),
  never in the database the model queries: otherwise the table would appear in the schema shown
  to the model, and model-written SQL could read other people's pending questions.

Either way, the pipeline re-validates the stored SQL before running it, so a tampered row still
has to pass the guardrails.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from t2sql.guardrails import ValidatedSQL
from t2sql.models import Confidence, Generation, SandboxReport

_log = logging.getLogger(__name__)


@dataclass
class PendingQuery:
    question: str
    generation: Generation
    validated: ValidatedSQL
    sandbox: SandboxReport
    confidence: Confidence
    expires_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    # Name of the API key that asked; only the same key can confirm. None: no keys configured.
    owner: str | None = None

    def to_json(self) -> str:
        return json.dumps(
            {
                "question": self.question,
                "generation": self.generation.model_dump(mode="json"),
                "validated": dataclasses.asdict(self.validated),
                "sandbox": self.sandbox.model_dump(mode="json"),
                "confidence": self.confidence.model_dump(mode="json"),
            }
        )

    @classmethod
    def from_payload(
        cls, payload: dict[str, Any], expires_at: datetime, owner: str | None = None
    ) -> PendingQuery:
        return cls(
            question=payload["question"],
            generation=Generation.model_validate(payload["generation"]),
            validated=ValidatedSQL(**payload["validated"]),
            sandbox=SandboxReport.model_validate(payload["sandbox"]),
            confidence=Confidence.model_validate(payload["confidence"]),
            expires_at=expires_at,
            owner=owner,
        )


class StoreError(Exception):
    """The confirmation store could not be reached. Callers must not run the query."""


class ConfirmationStore(Protocol):
    def put(self, item: PendingQuery) -> str:
        """Save the item and return a new single-use token. Sets ``item.expires_at``."""
        ...

    def pop(self, token: str, owner: str | None = None) -> PendingQuery | None:
        """Return and remove the item, or None if the token is unknown, used or expired.

        Another owner's token counts as unknown, and stays valid for its real owner.
        """
        ...


def new_token() -> str:
    return secrets.token_urlsafe(24)


class PendingStore:
    """In-memory, single-process store."""

    def __init__(self, ttl_seconds: int = 600) -> None:
        self.ttl = ttl_seconds
        self._items: dict[bytes, tuple[float, PendingQuery]] = {}
        self._lock = threading.Lock()

    def put(self, item: PendingQuery) -> str:
        token = new_token()
        deadline = time.monotonic() + self.ttl
        item.expires_at = datetime.now(UTC) + timedelta(seconds=self.ttl)
        with self._lock:
            self._purge()
            self._items[_token_hash(token, item.owner)] = (deadline, item)
        return token

    def pop(self, token: str, owner: str | None = None) -> PendingQuery | None:
        """Return and remove the item: each token can be confirmed once."""
        with self._lock:
            self._purge()
            entry = self._items.pop(_token_hash(token, owner), None)
        return entry[1] if entry else None

    def _purge(self) -> None:
        now = time.monotonic()
        for key in [k for k, (deadline, _) in self._items.items() if deadline < now]:
            del self._items[key]


def _token_hash(token: str, owner: str | None = None) -> bytes:
    # Tokens are 192 random bits, so a plain SHA-256 is enough: there is nothing to brute-force.
    # Only the hash is stored, so reading the table does not hand out usable tokens.
    # The owner is part of the hash, so a token only finds its row together with the name of
    # the key that asked. Names can't contain a colon, so the two parts can't be confused.
    value = token if owner is None else f"{owner}:{token}"
    return hashlib.sha256(value.encode()).digest()


_INSERT = text(
    """
    INSERT INTO pending_confirmations (token_hash, payload, expires_at)
    VALUES (:token_hash, CAST(:payload AS jsonb), now() + make_interval(secs => :ttl))
    RETURNING expires_at
    """
)
_PURGE = text("DELETE FROM pending_confirmations WHERE expires_at <= now()")
# One statement: of two concurrent confirms with the same token, only one gets the row back.
_POP = text(
    """
    DELETE FROM pending_confirmations
    WHERE token_hash = :token_hash AND expires_at > now()
    RETURNING payload, expires_at
    """
)


class PostgresPendingStore:
    """Pending confirmations in a Postgres table, shared by every worker process.

    Expiry uses the database clock, so workers with slightly different clocks agree on it.
    """

    def __init__(self, engine: Engine, ttl_seconds: int = 600) -> None:
        self.engine = engine
        self.ttl = ttl_seconds

    @classmethod
    def from_url(cls, url: str, ttl_seconds: int = 600) -> PostgresPendingStore:
        return cls(create_engine(url, pool_pre_ping=True), ttl_seconds)

    def put(self, item: PendingQuery) -> str:
        token = new_token()
        try:
            with self.engine.begin() as conn:
                conn.execute(_PURGE)
                item.expires_at = conn.execute(
                    _INSERT,
                    {
                        "token_hash": _token_hash(token, item.owner),
                        "payload": item.to_json(),
                        "ttl": self.ttl,
                    },
                ).scalar_one()
        except SQLAlchemyError as e:
            _log.exception("could not save a pending confirmation")
            raise StoreError("The confirmation store is unavailable.") from e
        return token

    def pop(self, token: str, owner: str | None = None) -> PendingQuery | None:
        try:
            with self.engine.begin() as conn:
                row = conn.execute(_POP, {"token_hash": _token_hash(token, owner)}).one_or_none()
        except SQLAlchemyError as e:
            _log.exception("could not read a pending confirmation")
            raise StoreError("The confirmation store is unavailable.") from e
        if row is None:
            return None
        return PendingQuery.from_payload(row.payload, row.expires_at, owner)
