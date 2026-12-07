"""Read the database schema with SQLAlchemy and render it for the prompt and the validator."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine, inspect


@dataclass(frozen=True)
class SchemaInfo:
    ddl: str  # compact, deterministic text shown to the model
    columns: dict[str, dict[str, str]]  # table -> {column: type}, used by sqlglot

    @property
    def tables(self) -> list[str]:
        return sorted(self.columns)


def introspect(engine: Engine, db_schema: str = "public") -> SchemaInfo:
    """Build a SchemaInfo from the live database.

    Output is sorted so the prompt prefix is byte-stable between requests (prompt caching).
    Run this with the same read-only role the queries use: it then only sees what it may query.
    """
    insp = inspect(engine)
    columns: dict[str, dict[str, str]] = {}
    blocks: list[str] = []

    for table in sorted(insp.get_table_names(schema=db_schema)):
        cols = insp.get_columns(table, schema=db_schema)
        pk = set(insp.get_pk_constraint(table, schema=db_schema).get("constrained_columns") or [])
        fks = {
            col: f"{fk['referred_table']}.{ref}"
            for fk in insp.get_foreign_keys(table, schema=db_schema)
            for col, ref in zip(fk["constrained_columns"], fk["referred_columns"], strict=False)
        }
        table_comment = (insp.get_table_comment(table, schema=db_schema) or {}).get("text")

        columns[table] = {c["name"]: _type_name(c["type"]) for c in cols}
        lines = [f"TABLE {table}" + (f"  -- {table_comment}" if table_comment else "")]
        for c in cols:
            parts = [f"  {c['name']} {_type_name(c['type'])}"]
            if c["name"] in pk and len(pk) == 1:
                parts.append("PRIMARY KEY")
            if c["name"] in fks:
                parts.append(f"REFERENCES {fks[c['name']]}")
            if not c.get("nullable", True) and c["name"] not in pk:
                parts.append("NOT NULL")
            line = " ".join(parts)
            if c.get("comment"):
                line += f"  -- {c['comment']}"
            lines.append(line)
        if len(pk) > 1:
            ordered = [c["name"] for c in cols if c["name"] in pk]
            lines.append(f"  PRIMARY KEY ({', '.join(ordered)})")
        blocks.append("\n".join(lines))

    return SchemaInfo(ddl="\n\n".join(blocks), columns=columns)


def _type_name(sql_type: object) -> str:
    name = str(sql_type)
    if name == "TIMESTAMP" and getattr(sql_type, "timezone", False):
        return "TIMESTAMPTZ"
    return name
