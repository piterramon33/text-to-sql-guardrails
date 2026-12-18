"""Pydantic models shared by the pipeline and the HTTP API."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Generation(BaseModel):
    """What the model returns for a question (validated from structured output)."""

    model_config = ConfigDict(extra="forbid")

    sql: str | None = Field(description="One PostgreSQL SELECT statement, or null if unanswerable.")
    confidence: float = Field(description="Self-reported confidence between 0 and 1.")
    explanation: str = Field(description="One or two sentences on how the query answers it.")
    assumptions: list[str] = Field(description="Interpretations made where the question is vague.")
    unanswerable_reason: str | None = Field(
        description="Why the schema cannot answer the question, when sql is null."
    )


class Status(StrEnum):
    EXECUTED = "executed"
    NEEDS_CONFIRMATION = "needs_confirmation"
    REJECTED = "rejected"
    UNANSWERABLE = "unanswerable"
    ERROR = "error"


class GuardrailReport(BaseModel):
    passed: bool
    checks: list[str] = Field(default_factory=list, description="Checks that ran and passed.")
    violation: str | None = None
    violation_code: str | None = None
    warnings: list[str] = Field(default_factory=list)
    tables: list[str] = Field(default_factory=list)
    limit_applied: int | None = None


class SandboxReport(BaseModel):
    """Dry run on the sandbox copy, plus the planner's estimate on the real database."""

    ran: bool = False
    database: str | None = None
    row_count: int | None = None
    duration_ms: float | None = None
    error: str | None = None
    repairs: int = 0
    repaired_errors: list[str] = Field(
        default_factory=list,
        description="Each error the model was asked to fix (SQL parser or sandbox), in order.",
    )
    target_plan_rows: float | None = Field(None, description="EXPLAIN estimate on the target.")
    target_plan_cost: float | None = Field(None, description="EXPLAIN total cost on the target.")


class Confidence(BaseModel):
    score: float
    model_score: float
    threshold: float
    reasons: list[str] = Field(default_factory=list)


class QueryResult(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    duration_ms: float


class QueryRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2_000)


class ConfirmRequest(BaseModel):
    token: str


class ValidateRequest(BaseModel):
    sql: str = Field(max_length=20_000)


class QueryResponse(BaseModel):
    """Everything a user needs to audit the answer: the SQL that ran, why, and how sure we are."""

    status: Status
    question: str
    generated_sql: str | None = Field(None, description="SQL exactly as the model wrote it.")
    executed_sql: str | None = Field(
        None, description="Normalised SQL that passed the guardrails (this is what runs)."
    )
    explanation: str | None = None
    assumptions: list[str] = Field(default_factory=list)
    message: str | None = None
    guardrails: GuardrailReport | None = None
    sandbox: SandboxReport | None = None
    confidence: Confidence | None = None
    result: QueryResult | None = None
    confirmation_token: str | None = None
    confirmation_expires_at: datetime | None = None
