"""FastAPI app: POST /query, POST /query/confirm, GET /schema, GET /health."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from t2sql.auth import find_caller
from t2sql.config import Settings, get_settings
from t2sql.executor import PostgresExecutor
from t2sql.llm import ClaudeSQLGenerator
from t2sql.models import (
    ConfirmRequest,
    GuardrailReport,
    QueryRequest,
    QueryResponse,
    ValidateRequest,
)
from t2sql.pipeline import Pipeline
from t2sql.schema import introspect
from t2sql.store import PostgresPendingStore, StoreError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
_log = logging.getLogger(__name__)

# auto_error=False: with no keys configured, a request without the header is fine.
_bearer = HTTPBearer(auto_error=False, description="A key from T2SQL_API_KEYS")


def require_key(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> str | None:
    """Return the name of the caller's API key, or None when no keys are configured."""
    keys: dict[str, bytes] = request.app.state.api_keys
    if not keys:
        return None
    caller = find_caller(keys, credentials.credentials) if credentials else None
    if caller is None:
        raise HTTPException(
            401,
            "Missing or unknown API key. Send it as 'Authorization: Bearer <key>'.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return caller


Caller = Annotated[str | None, Depends(require_key)]


def build_pipeline(settings: Settings) -> Pipeline:
    target = PostgresExecutor.from_url(
        settings.database_url,
        name="target",
        max_rows=settings.max_rows,
        timeout_ms=settings.statement_timeout_ms,
    )
    sandbox = (
        PostgresExecutor.from_url(
            settings.sandbox_database_url,
            name="sandbox",
            max_rows=settings.max_rows,
            timeout_ms=settings.statement_timeout_ms,
        )
        if settings.sandbox_database_url
        else target
    )
    return Pipeline(
        generator=ClaudeSQLGenerator(
            # An empty ANTHROPIC_API_KEY= line falls back to the SDK's own credential lookup.
            api_key=(
                settings.anthropic_api_key.get_secret_value() or None
                if settings.anthropic_api_key is not None
                else None
            ),
            model=settings.anthropic_model,
            effort=settings.effort,
            use_refusal_fallback=settings.use_refusal_fallback,
        ),
        schema=introspect(target.engine, settings.db_schema),
        sandbox=sandbox,
        target=target,
        settings=settings,
        store=(
            PostgresPendingStore.from_url(
                settings.confirmation_store_url, settings.confirmation_ttl_seconds
            )
            if settings.confirmation_store_url
            else None
        ),
    )


def create_app(pipeline: Pipeline | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.pipeline = pipeline or build_pipeline(get_settings())
        app.state.api_keys = app.state.pipeline.settings.api_key_digests()
        if not app.state.api_keys:
            _log.warning(
                "T2SQL_API_KEYS is not set: anyone who can reach this server can query the "
                "database and spend your Claude credit. Set it before exposing the API."
            )
        yield

    app = FastAPI(
        title="Text-to-SQL with Guardrails",
        version="0.1.0",
        description=(
            "Ask questions in plain language. Claude writes SQL, sqlglot blocks anything that "
            "is not a read, a sandbox dry run catches errors, low-confidence queries wait for "
            "confirmation, and every answer comes back with the SQL that produced it."
        ),
        lifespan=lifespan,
    )

    def get_pipeline(request: Request) -> Pipeline:
        return request.app.state.pipeline

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    # Everything else goes on this router, so a new endpoint needs a key by default.
    router = APIRouter(dependencies=[Depends(require_key)])

    @router.get("/schema")
    def schema(request: Request) -> dict:
        p = get_pipeline(request)
        return {"tables": p.schema.tables, "ddl": p.schema.ddl}

    # Plain `def` endpoints: FastAPI runs them in a worker thread, so blocking DB and
    # HTTP calls do not stall the event loop.
    @router.post("/query", response_model=QueryResponse, response_model_exclude_none=True)
    def query(body: QueryRequest, request: Request, caller: Caller) -> QueryResponse:
        return get_pipeline(request).ask(body.question, caller)

    @router.post("/query/confirm", response_model=QueryResponse, response_model_exclude_none=True)
    def confirm(body: ConfirmRequest, request: Request, caller: Caller) -> QueryResponse:
        try:
            resp = get_pipeline(request).confirm(body.token, caller)
        except StoreError as e:
            raise HTTPException(503, f"{e} Nothing was run; try again shortly.") from e
        if resp is None:
            raise HTTPException(404, "Unknown or expired confirmation token.")
        return resp

    @router.post("/validate", response_model=GuardrailReport, response_model_exclude_none=True)
    def validate(body: ValidateRequest, request: Request) -> GuardrailReport:
        """Run only the guardrails on a piece of SQL. Nothing is executed."""
        return get_pipeline(request).check(body.sql)

    app.include_router(router)
    return app


app = create_app()
