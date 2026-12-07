"""Run validated SQL in a locked-down, read-only transaction that is always rolled back."""

from __future__ import annotations

import datetime as dt
import json
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy import Engine, create_engine


class QueryError(Exception):
    """The database rejected or aborted the query (syntax, unknown column, timeout...)."""


@dataclass
class PlanEstimate:
    rows: float
    total_cost: float


@dataclass
class Rows:
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool
    duration_ms: float


class Executor(Protocol):
    name: str

    def explain(self, sql: str) -> PlanEstimate: ...
    def run(self, sql: str) -> Rows: ...


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    if isinstance(value, uuid.UUID | dt.timedelta):
        return str(value)
    if isinstance(value, bytes | bytearray | memoryview):
        return f"<{len(bytes(value))} bytes>"
    return value


class PostgresExecutor:
    """Executes on a Postgres engine whose role should be SELECT-only.

    Defence in depth around the role grants: READ ONLY transaction, per-statement timeout,
    capped fetch, and an unconditional rollback.
    """

    def __init__(self, engine: Engine, *, name: str, max_rows: int, timeout_ms: int) -> None:
        self.engine = engine
        self.name = name
        self.max_rows = max_rows
        self.timeout_ms = int(timeout_ms)

    @classmethod
    def from_url(cls, url: str, *, name: str, max_rows: int, timeout_ms: int) -> PostgresExecutor:
        engine = create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)
        return cls(engine, name=name, max_rows=max_rows, timeout_ms=timeout_ms)

    def _execute(self, sql: str, fetch: int | None) -> tuple[list[str], list[tuple], float]:
        # Use the raw DBAPI cursor with no parameters: the SQL is passed through untouched, so
        # literals such as '%a%' or ':x' are never treated as bind placeholders.
        raw = self.engine.raw_connection()
        try:
            cur = raw.cursor()
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute(f"SET LOCAL statement_timeout = {self.timeout_ms}")
            cur.execute("SET LOCAL lock_timeout = 1000")
            start = time.perf_counter()
            try:
                cur.execute(sql)
            except Exception as e:
                raise QueryError(_db_message(e)) from e
            elapsed = (time.perf_counter() - start) * 1000
            cols = [d[0] for d in cur.description or []]
            rows = cur.fetchmany(fetch) if fetch else cur.fetchall()
            return cols, rows, elapsed
        finally:
            try:
                raw.rollback()
            finally:
                raw.close()

    def explain(self, sql: str) -> PlanEstimate:
        _, rows, _ = self._execute(f"EXPLAIN (FORMAT JSON) {sql}", fetch=None)
        doc = rows[0][0]
        if isinstance(doc, str):
            doc = json.loads(doc)
        plan = doc[0]["Plan"]
        return PlanEstimate(rows=float(plan["Plan Rows"]), total_cost=float(plan["Total Cost"]))

    def run(self, sql: str) -> Rows:
        cols, rows, elapsed = self._execute(sql, fetch=self.max_rows + 1)
        truncated = len(rows) > self.max_rows
        rows = rows[: self.max_rows]
        return Rows(
            columns=cols,
            rows=[[_jsonable(v) for v in r] for r in rows],
            truncated=truncated,
            duration_ms=round(elapsed, 2),
        )


def _db_message(e: Exception) -> str:
    # psycopg exposes the server message without the driver noise.
    diag = getattr(e, "diag", None)
    primary = getattr(diag, "message_primary", None)
    return primary or str(e).splitlines()[0]
