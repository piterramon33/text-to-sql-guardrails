"""Server-side store for low-confidence queries awaiting user confirmation.

The confirm endpoint only accepts a token, never SQL, so it cannot be used to run arbitrary
queries. In-memory and single-process; swap for Redis or a table when running several workers.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from t2sql.guardrails import ValidatedSQL
from t2sql.models import Confidence, Generation, SandboxReport


@dataclass
class PendingQuery:
    question: str
    generation: Generation
    validated: ValidatedSQL
    sandbox: SandboxReport
    confidence: Confidence
    expires_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class PendingStore:
    def __init__(self, ttl_seconds: int = 600) -> None:
        self.ttl = ttl_seconds
        self._items: dict[str, tuple[float, PendingQuery]] = {}
        self._lock = threading.Lock()

    def put(self, item: PendingQuery) -> str:
        token = secrets.token_urlsafe(24)
        deadline = time.monotonic() + self.ttl
        item.expires_at = datetime.now(UTC) + timedelta(seconds=self.ttl)
        with self._lock:
            self._purge()
            self._items[token] = (deadline, item)
        return token

    def pop(self, token: str) -> PendingQuery | None:
        """Return and remove the item: each token can be confirmed once."""
        with self._lock:
            self._purge()
            entry = self._items.pop(token, None)
        return entry[1] if entry else None

    def _purge(self) -> None:
        now = time.monotonic()
        for key in [k for k, (deadline, _) in self._items.items() if deadline < now]:
            del self._items[key]
