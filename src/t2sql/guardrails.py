"""Static SQL guardrails built on sqlglot.

The model's SQL is never executed as written. It is parsed into an AST, checked against an
allowlist (one read-only query over known tables) and a denylist (writes, locks, side-effecting
functions), given a row LIMIT, and re-rendered. The re-rendered SQL is what runs.

The database role is SELECT-only and every query runs in a READ ONLY transaction, so these
checks are one layer of several, not the only one.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

from t2sql.models import GuardrailReport

DIALECT = "postgres"

# Node types that must not appear anywhere in the tree (a CTE can hide a DELETE ... RETURNING).
_FORBIDDEN_NODE_NAMES = (
    "Insert",
    "Update",
    "Delete",
    "Merge",
    "Create",
    "Drop",
    "Alter",
    "AlterColumn",
    "TruncateTable",
    "Command",
    "Copy",
    "Grant",
    "Revoke",
    "Into",
    "Lock",
    "Set",
    "Transaction",
    "Commit",
    "Rollback",
    "Use",
    "Pragma",
    "Analyze",
    "Comment",
    "Refresh",
    "LoadData",
    "Kill",
)
FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = tuple(
    getattr(exp, name) for name in _FORBIDDEN_NODE_NAMES if hasattr(exp, name)
)

# Functions with side effects, file/network access, sleeps, or that run SQL from a string.
DENIED_FUNCTIONS = frozenset(
    {
        "set_config",
        "current_setting",
        "setval",
        "nextval",
        "query_to_xml",
        "query_to_xml_and_xmlschema",
        "query_to_xmlschema",
        "table_to_xml",
        "cursor_to_xml",
        "schema_to_xml",
        "database_to_xml",
        "txid_current",
        "version",
        "inet_server_addr",
        "inet_server_port",
    }
)
DENIED_FUNCTION_PREFIXES = ("pg_", "lo_", "dblink")

# Violations the model may get one more try at. Only SQL that doesn't parse at all (a typo, a
# reserved word used as an alias) qualifies. Everything else is a policy decision: a write, an
# unknown table or a second statement is final, so the model can't retry its way past a check.
REPAIRABLE_VIOLATIONS = frozenset({"parse_error"})

_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")  # sqlglot underlines the error position this way

_log = logging.getLogger(__name__)


class GuardrailViolation(Exception):
    def __init__(self, code: str, message: str, checks: list[str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.checks = checks or []

    def report(self) -> GuardrailReport:
        return GuardrailReport(
            passed=False, checks=self.checks, violation=self.message, violation_code=self.code
        )


@dataclass
class ValidatedSQL:
    sql: str
    tables: list[str]
    limit_applied: int | None
    checks: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def report(self) -> GuardrailReport:
        return GuardrailReport(
            passed=True,
            checks=self.checks,
            warnings=self.warnings,
            tables=self.tables,
            limit_applied=self.limit_applied,
        )


def _function_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.name).lower()
    return node.sql_name().lower()


def _cte_references(tree: exp.Expression) -> set[int] | None:
    """ids of Table nodes that read a CTE visible in their own scope.

    A CTE is only visible inside the query that defines it, so a global "is there a CTE with
    this name anywhere" check would let `... FROM pg_user WHERE EXISTS (WITH pg_user AS (...)
    ...)` read the real catalog. Returns None if sqlglot cannot build the scopes (fail closed).
    """
    try:
        scopes = traverse_scope(tree)
    except Exception:
        return None
    refs: set[int] = set()
    for scope in scopes:
        visible = {name.lower() for name in scope.cte_sources}
        for table in scope.tables:
            if not table.db and table.name.lower() in visible:
                refs.add(id(table))
    return refs


def _parse_single(sql: str) -> exp.Expression:
    # sqlglot logs a warning when it falls back to an opaque Command; we reject those anyway.
    logging.getLogger("sqlglot").setLevel(logging.ERROR)
    try:
        statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except ParseError as e:
        detail = _ANSI_ESCAPE.sub("", str(e))
        raise GuardrailViolation("parse_error", f"SQL could not be parsed: {detail}") from e
    if len(statements) != 1:
        raise GuardrailViolation(
            "multiple_statements", f"Expected exactly one statement, got {len(statements)}."
        )
    return statements[0]


def _apply_limit(tree: exp.Query, max_rows: int) -> tuple[exp.Query, int]:
    limit = tree.args.get("limit")
    if limit is not None:
        value = limit.expression
        if isinstance(value, exp.Literal) and value.is_int and int(value.this) <= max_rows:
            return tree, int(value.this)
        if not isinstance(value, exp.Literal):
            # LIMIT computed from an expression: wrap so the outer cap always holds.
            wrapped = exp.select("*").from_(tree.subquery("guarded")).limit(max_rows)
            return wrapped, max_rows
    return tree.limit(max_rows), max_rows


def validate_sql(
    sql: str,
    schema: dict[str, dict[str, str]],
    *,
    db_schema: str = "public",
    max_rows: int = 500,
    max_chars: int = 10_000,
) -> ValidatedSQL:
    """Validate model SQL against the guardrails. Raises GuardrailViolation on failure.

    ``schema`` maps table name -> {column name: SQL type} for the tables the user may query.
    """
    checks: list[str] = []
    warnings: list[str] = []

    def fail(code: str, message: str) -> GuardrailViolation:
        return GuardrailViolation(code, message, checks.copy())

    sql = (sql or "").strip().rstrip(";").strip()
    if not sql:
        raise fail("empty", "No SQL to validate.")
    if len(sql) > max_chars:
        raise fail("too_long", f"SQL is longer than {max_chars} characters.")
    checks.append("size")

    tree = _parse_single(sql)
    checks.append("parses_as_single_statement")

    if not isinstance(tree, exp.Select | exp.SetOperation):
        raise fail(
            "not_a_select",
            f"Only SELECT queries are allowed; got {type(tree).__name__.upper()}.",
        )
    checks.append("root_is_select")

    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise fail(
                "forbidden_operation",
                f"Forbidden operation inside the query: {type(node).__name__.upper()}.",
            )
    checks.append("no_write_or_lock_operations")

    for fn in tree.find_all(exp.Func):
        name = _function_name(fn)
        if name in DENIED_FUNCTIONS or name.startswith(DENIED_FUNCTION_PREFIXES):
            raise fail("forbidden_function", f"Function '{name}' is not allowed.")
    checks.append("no_dangerous_functions")

    cte_refs = _cte_references(tree)
    if cte_refs is None:
        raise fail("unresolvable_scope", "Could not resolve which tables the query reads.")
    known = {t.lower() for t in schema}
    tables: set[str] = set()
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            continue  # table function such as generate_series(); its name was checked above
        if id(table) in cte_refs:
            continue  # reads a CTE that is visible at this point in the query
        name = table.name.lower()
        if table.catalog:
            raise fail("cross_database", f"Cross-database reference '{table.sql()}' not allowed.")
        if table.db and table.db.lower() != db_schema.lower():
            raise fail("schema_not_allowed", f"Schema '{table.db}' is not allowed.")
        if name not in known:
            raise fail("unknown_table", f"Table '{table.name}' is not in the allowed schema.")
        tables.add(name)
    checks.append("tables_in_allowlist")

    try:
        qualify(
            tree.copy(),
            schema=schema,
            dialect=DIALECT,
            validate_qualify_columns=True,
            identify=False,
        )
        checks.append("columns_resolve")
    except OptimizeError as e:
        warnings.append(f"Column check could not confirm every column: {e}")
    except Exception as e:  # sqlglot's optimizer can raise other errors on exotic SQL
        warnings.append(f"Column check skipped ({type(e).__name__}).")

    tree, limit = _apply_limit(tree, max_rows)
    checks.append("row_limit")

    return ValidatedSQL(
        sql=tree.sql(dialect=DIALECT, pretty=True),
        tables=sorted(tables),
        limit_applied=limit,
        checks=checks,
        warnings=warnings,
    )
