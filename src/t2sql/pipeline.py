"""The five-step flow: generate -> guard -> sandbox -> confidence gate -> execute and explain."""

from __future__ import annotations

import json
import logging

from t2sql.confidence import Signals, score
from t2sql.config import Settings
from t2sql.executor import Executor, QueryError
from t2sql.guardrails import REPAIRABLE_VIOLATIONS, GuardrailViolation, ValidatedSQL, validate_sql
from t2sql.llm import GenerationError, SQLGenerator
from t2sql.models import (
    Generation,
    GuardrailReport,
    QueryResponse,
    QueryResult,
    SandboxReport,
    Status,
)
from t2sql.schema import SchemaInfo
from t2sql.store import ConfirmationStore, PendingQuery, PendingStore, StoreError

audit_log = logging.getLogger("t2sql.audit")


class Pipeline:
    def __init__(
        self,
        *,
        generator: SQLGenerator,
        schema: SchemaInfo,
        sandbox: Executor,
        target: Executor,
        settings: Settings,
        store: ConfirmationStore | None = None,
    ) -> None:
        self.generator = generator
        self.schema = schema
        self.sandbox = sandbox
        self.target = target
        self.settings = settings
        self.store = store or PendingStore(settings.confirmation_ttl_seconds)

    # -- public API ---------------------------------------------------------------------------

    # `caller` is the name of the API key behind a request, or None when no keys are set.

    def ask(self, question: str, caller: str | None = None) -> QueryResponse:
        resp = self._ask(question, caller)
        self._audit(resp, caller)
        return resp

    def check(self, sql: str) -> GuardrailReport:
        """Guardrails only, for auditing a piece of SQL. Nothing is executed."""
        try:
            return self._validate(sql).report()
        except GuardrailViolation as e:
            return e.report()

    def confirm(self, token: str, caller: str | None = None) -> QueryResponse | None:
        """Run a stored query once, for the caller who asked.

        Raises StoreError if the store is unreachable; nothing runs.
        """
        pending = self.store.pop(token, caller)
        if pending is None:
            return None
        resp = QueryResponse(
            status=Status.EXECUTED,
            question=pending.question,
            generated_sql=pending.generation.sql,
            explanation=pending.generation.explanation,
            assumptions=pending.generation.assumptions,
            sandbox=pending.sandbox,
            confidence=pending.confidence,
            message="Ran after user confirmation.",
        )
        # Re-check the stored SQL: the store may be a shared table, so a row that was changed
        # behind our back still has to pass the guardrails before it runs.
        try:
            validated = self._validate(pending.validated.sql)
        except GuardrailViolation as e:
            resp.status, resp.guardrails, resp.message = Status.REJECTED, e.report(), e.message
            self._audit(resp, caller)
            return resp
        resp.guardrails = validated.report()
        resp.executed_sql = validated.sql
        self._execute_target(resp, validated)
        self._audit(resp, caller)
        return resp

    # -- steps --------------------------------------------------------------------------------

    def _ask(self, question: str, caller: str | None) -> QueryResponse:
        resp = QueryResponse(status=Status.ERROR, question=question)

        # 01 schema + question -> model
        try:
            gen = self.generator.generate(question, self.schema.ddl)
        except GenerationError as e:
            resp.message = str(e)
            return resp

        sandbox = SandboxReport(database=self.sandbox.name)
        while True:
            # Each round describes only the latest attempt; nothing carries over from a repair.
            resp.generated_sql = gen.sql
            resp.explanation = gen.explanation
            resp.assumptions = gen.assumptions
            resp.guardrails, resp.executed_sql, resp.message = None, None, None
            if gen.sql is None:
                resp.status = Status.UNANSWERABLE
                resp.message = gen.unanswerable_reason or "The schema cannot answer this question."
                return resp

            # 02 parse with sqlglot, block anything that is not a plain read. SQL that doesn't
            # parse gets the shared repair round-trip; every other violation is final.
            try:
                validated = self._validate(gen.sql)
            except GuardrailViolation as e:
                if e.code not in REPAIRABLE_VIOLATIONS or not self._can_repair(sandbox):
                    resp.status, resp.guardrails, resp.message = (
                        Status.REJECTED,
                        e.report(),
                        e.message,
                    )
                    if sandbox.repairs:
                        resp.sandbox = sandbox
                    return resp
                try:
                    gen = self._repair(question, sandbox, gen.sql, f"the SQL parser: {e.message}")
                except GenerationError as ge:
                    resp.status, resp.sandbox, resp.message = Status.ERROR, sandbox, str(ge)
                    return resp
                continue
            resp.guardrails = validated.report()
            resp.executed_sql = validated.sql

            # 03 read-only dry run on the sandbox; the same repair round-trip on DB errors
            try:
                rows = self.sandbox.run(validated.sql)
                sandbox.ran, sandbox.error = True, None
                sandbox.row_count, sandbox.duration_ms = len(rows.rows), rows.duration_ms
                break
            except QueryError as e:
                sandbox.ran, sandbox.error = True, str(e)
                if not self._can_repair(sandbox):
                    resp.status, resp.sandbox = Status.ERROR, sandbox
                    resp.message = f"Query failed in the sandbox: {e}"
                    return resp
                try:
                    gen = self._repair(
                        question, sandbox, validated.sql, f"the sandbox database: {e}"
                    )
                except GenerationError as ge:
                    resp.status, resp.sandbox, resp.message = Status.ERROR, sandbox, str(ge)
                    return resp
        resp.sandbox = sandbox

        # Cost check against the real data (EXPLAIN only plans, it does not run the query).
        try:
            plan = self.target.explain(validated.sql)
        except QueryError as e:
            resp.status, resp.message = Status.ERROR, f"Could not plan the query: {e}"
            return resp
        sandbox.target_plan_rows, sandbox.target_plan_cost = plan.rows, plan.total_cost
        if plan.total_cost > self.settings.max_plan_cost:
            resp.status = Status.REJECTED
            resp.guardrails = GuardrailReport(
                passed=False,
                checks=validated.checks,
                violation_code="plan_too_expensive",
                violation=(
                    f"Estimated cost {plan.total_cost:,.0f} exceeds the limit "
                    f"{self.settings.max_plan_cost:,.0f}."
                ),
            )
            resp.message = resp.guardrails.violation
            return resp

        # 04 confidence gate
        resp.confidence = score(
            Signals(
                model_score=gen.confidence,
                assumptions=len(gen.assumptions),
                guardrail_warnings=len(validated.warnings),
                repairs=sandbox.repairs,
                sandbox_rows=sandbox.row_count,
                plan_rows=plan.rows,
                max_rows=self.settings.max_rows,
            ),
            self.settings.confidence_threshold,
        )
        if resp.confidence.score < self.settings.confidence_threshold:
            pending = PendingQuery(question, gen, validated, sandbox, resp.confidence, owner=caller)
            try:
                resp.confirmation_token = self.store.put(pending)
            except StoreError as e:
                # Fail closed: a query that can't be held for confirmation is not run either.
                resp.status = Status.ERROR
                resp.message = f"{e} The query needs confirmation, so it was not run."
                return resp
            resp.confirmation_expires_at = pending.expires_at
            resp.status = Status.NEEDS_CONFIRMATION
            resp.message = "Low confidence: review the SQL and assumptions, then confirm to run."
            return resp

        # 05 run on the target and return results with the SQL for audit
        self._execute_target(resp, validated)
        return resp

    def _can_repair(self, sandbox: SandboxReport) -> bool:
        return sandbox.repairs < self.settings.max_repairs

    def _repair(self, question: str, sandbox: SandboxReport, sql: str, error: str) -> Generation:
        """Ask the model to fix its query. Parser and sandbox errors share one repair budget."""
        sandbox.repairs += 1
        sandbox.repaired_errors.append(f"Error from {error}")
        return self.generator.generate(
            question, self.schema.ddl, feedback=f"SQL:\n{sql}\nError from {error}"
        )

    def _validate(self, sql: str) -> ValidatedSQL:
        return validate_sql(
            sql,
            self.schema.columns,
            db_schema=self.settings.db_schema,
            max_rows=self.settings.max_rows,
            max_chars=self.settings.max_sql_chars,
        )

    def _execute_target(self, resp: QueryResponse, validated: ValidatedSQL) -> None:
        try:
            rows = self.target.run(validated.sql)
        except QueryError as e:
            resp.status, resp.message = Status.ERROR, f"Query failed on the database: {e}"
            return
        resp.status = Status.EXECUTED
        resp.result = QueryResult(
            columns=rows.columns,
            rows=rows.rows,
            row_count=len(rows.rows),
            truncated=rows.truncated,
            duration_ms=rows.duration_ms,
        )

    @staticmethod
    def _audit(resp: QueryResponse, caller: str | None) -> None:
        audit_log.info(
            json.dumps(
                {
                    "caller": caller,
                    "status": resp.status.value,
                    "question": resp.question,
                    "executed_sql": resp.executed_sql,
                    "confidence": resp.confidence.score if resp.confidence else None,
                    "violation": resp.guardrails.violation_code if resp.guardrails else None,
                    "rows": resp.result.row_count if resp.result else None,
                }
            )
        )
