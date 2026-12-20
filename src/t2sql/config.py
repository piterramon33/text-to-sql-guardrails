"""Runtime configuration, loaded from environment variables (or a local .env file)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from t2sql.auth import parse_api_keys


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="T2SQL_",
        extra="ignore",
        # Validation errors would otherwise print the rejected value, API keys included.
        hide_input_in_errors=True,
    )

    # --- API access -------------------------------------------------------------------------
    # Comma-separated name:key pairs, e.g. "alice:<key>,bob:<key>". Every endpoint except
    # /health then needs one of the keys. Unset: no authentication, for local use only.
    # A plain string, because pydantic-settings would expect a list or dict as JSON.
    api_keys: SecretStr | None = None

    # --- Databases -------------------------------------------------------------------------
    # Both URLs should log in as a SELECT-only role (see db/init). The sandbox is a small copy
    # of the target with the same schema; every query runs there first.
    database_url: str = "postgresql+psycopg://t2sql_reader:reader_dev_only@localhost:55432/shop"
    sandbox_database_url: str | None = (
        "postgresql+psycopg://t2sql_reader:reader_dev_only@localhost:55432/shop_sandbox"
    )
    db_schema: str = "public"

    # --- Claude ----------------------------------------------------------------------------
    # Read from ANTHROPIC_API_KEY (environment or .env). When unset, the SDK falls back to its
    # own credential lookup (e.g. a profile from `ant auth login`).
    anthropic_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("ANTHROPIC_API_KEY", "T2SQL_ANTHROPIC_API_KEY")
    )
    anthropic_model: str = "claude-opus-5-5"
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    # Server-side refusal fallback (Claude API only). Set to false on Bedrock/Vertex/Foundry.
    use_refusal_fallback: bool = True
    max_repairs: int = Field(default=1, ge=0, le=3)

    # --- Guardrails ------------------------------------------------------------------------
    max_rows: int = Field(default=500, ge=1, le=10_000)
    statement_timeout_ms: int = Field(default=5_000, ge=100)
    max_sql_chars: int = 10_000
    # EXPLAIN total-cost ceiling; plans above it are rejected before they touch the target DB.
    max_plan_cost: float = 5_000_000.0

    # --- Confidence gate -------------------------------------------------------------------
    confidence_threshold: float = Field(default=0.7, ge=0.0, le=1.0)
    confirmation_ttl_seconds: int = Field(default=600, ge=1)
    # Where queries waiting for confirmation are kept. Unset: in memory, one process only.
    # Set it to a database of its own with a role that can write one table (see db/app.sql),
    # never to the database the model queries.
    confirmation_store_url: str | None = None

    @field_validator("api_keys")
    @classmethod
    def _check_api_keys(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            parse_api_keys(value.get_secret_value())
        return value

    def api_key_digests(self) -> dict[str, bytes]:
        """Key name -> SHA-256 of the key. Empty when the API needs no key."""
        return parse_api_keys(self.api_keys.get_secret_value() if self.api_keys else "")


@lru_cache
def get_settings() -> Settings:
    return Settings()
