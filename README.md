# Text-to-SQL with Guardrails

Ask a database questions in plain language. Claude writes the SQL. The SQL can't change your data,
gets tested on a sandbox copy first, waits for you when the model isn't sure, and always comes back
alongside the results so you can check it.

**Stack:** Python · Claude API · FastAPI · Pydantic · SQLAlchemy · PostgreSQL · sqlglot

![Demo: Claude answers a clear question, a vague question waits for confirmation, and a DELETE hidden in a CTE is blocked](docs/demo.gif)

<sub>Recorded from a live run (Claude Opus 5.5 and the demo Postgres) with
[`scripts/make_demo_gif.py`](scripts/make_demo_gif.py). Each scene shows a real API response.
The last scene sends SQL straight to the guardrails, because Claude is instructed not to write
data-changing queries. See the plain-text transcript in [`docs/demo.txt`](docs/demo.txt).</sub>

```
question ──► 01 Claude ──► 02 sqlglot ──► 03 sandbox ──► 04 confidence ──► 05 target DB
             schema +       one SELECT,    read-only      model score       read-only run,
             question       no writes,     dry run,       + observed        results + the
             → JSON         known tables,  repair once    signals; low →    exact SQL that
                            LIMIT added    on DB error    ask to confirm    ran
```

## The five steps

| # | Step | Where | What it does |
|---|------|-------|--------------|
| 01 | **Schema + question to the model** | [`llm.py`](src/t2sql/llm.py), [`schema.py`](src/t2sql/schema.py) | The schema is introspected with SQLAlchemy, including column comments (e.g. which values `status` can take), and rendered in a stable order. Claude answers through **structured outputs** with `sql`, `confidence`, `explanation`, `assumptions`, and `unanswerable_reason`. When the schema can't answer the question, the model returns `sql: null` instead of inventing a query. |
| 02 | **Parse with sqlglot, block anything destructive** | [`guardrails.py`](src/t2sql/guardrails.py) | Exactly one statement. The root must be `SELECT`/`UNION`/... The **whole tree** is walked, so `WITH x AS (DELETE … RETURNING *) SELECT …` is caught, as are `SELECT INTO`, `FOR UPDATE`, `pg_sleep`, `pg_read_file`, `dblink`, `set_config`, `query_to_xml`, and similar. Tables must be in the allowed schema (no `pg_catalog`, no `information_schema`). A `LIMIT` is added or capped. The SQL is **re-rendered from the AST**, and that version is what runs. |
| 03 | **Read-only run on a sandbox first** | [`executor.py`](src/t2sql/executor.py), [`db/init`](db/init/10_setup.sh) | The query runs on `shop_sandbox`, a small copy with the same schema. It runs as a SELECT-only role, inside `SET TRANSACTION READ ONLY` with a `statement_timeout`, a capped fetch, and an unconditional rollback. If the database rejects it (e.g. unknown column), the error goes back to Claude for **one repair**. `EXPLAIN` on the real database then rejects plans that are too expensive. |
| 04 | **Confidence score, confirm when low** | [`confidence.py`](src/t2sql/confidence.py), [`store.py`](src/t2sql/store.py) | The model's self-reported score is adjusted by signals we can observe: assumptions made, columns that didn't resolve, a repair round, zero rows on the sandbox, and a large plan. Every adjustment is returned as a readable reason. Below the threshold, the API returns `needs_confirmation` with a single-use token. Confirming runs the **server-stored** SQL, so the confirm endpoint can never run arbitrary SQL. |
| 05 | **Results plus the SQL** | [`pipeline.py`](src/t2sql/pipeline.py), [`api.py`](src/t2sql/api.py) | Each response includes `generated_sql` (what the model wrote), `executed_sql` (what actually ran), the guardrail checks, the sandbox report, the confidence breakdown, and the rows. Each request is also written as one JSON line to the `t2sql.audit` log. |

### Defence in depth

The sqlglot layer is the first line, not the only one. Even if it were bypassed, the database blocks
writes in three ways:

1. The `t2sql_reader` role only has `SELECT` grants.
2. That role defaults to `default_transaction_read_only = on`.
3. Every query runs in an explicit `READ ONLY` transaction that is rolled back.

The integration tests check this by sending `DELETE`, `UPDATE`, `CREATE`, and writable CTEs
**straight to the executor**, skipping the guardrails.

## Quickstart

Requirements: Docker, [uv](https://docs.astral.sh/uv/), and a Claude API key.

```bash
cp .env.example .env              # add your ANTHROPIC_API_KEY
docker compose up -d --wait db    # Postgres on :55432, seeded with fictional data
uv sync
uv run uvicorn t2sql.api:app --reload
```

Open http://localhost:8000/docs, or:

```bash
curl -s localhost:8000/query -H 'content-type: application/json' \
  -d '{"question": "Revenue by product category, excluding cancelled orders"}' | jq
```

### From the terminal

```bash
uv run t2sql-ask "Revenue by product category, excluding cancelled orders"
uv run t2sql-ask --check "DELETE FROM orders"     # guardrails only; nothing is executed
```

`t2sql-ask` prints the status, the confidence and the reasons for it, the guardrail checks, the
SQL that ran, and a table of results. For low-confidence answers it asks `Run it? [y/N]` before
anything runs. Set `T2SQL_API_URL` if the API is not on `localhost:8000`.

To run the API in Docker as well (experimental): `docker compose --profile api up -d --build`.
If port 8000 is taken, set `API_PORT`.

### Example response (trimmed)

```json
{
  "status": "executed",
  "question": "Revenue by product category, excluding cancelled orders",
  "generated_sql": "SELECT p.category, round(sum(oi.quantity*oi.unit_price),2) AS revenue FROM ...",
  "executed_sql": "SELECT\n  p.category,\n  ROUND(SUM(oi.quantity * oi.unit_price), 2) AS revenue\nFROM order_items AS oi\n...\nLIMIT 500",
  "guardrails": {
    "passed": true,
    "checks": ["size", "parses_as_single_statement", "root_is_select", "no_write_or_lock_operations",
               "no_dangerous_functions", "tables_in_allowlist", "columns_resolve", "row_limit"],
    "tables": ["order_items", "orders", "products"],
    "limit_applied": 500
  },
  "sandbox": { "ran": true, "database": "sandbox", "row_count": 5, "repairs": 0,
               "target_plan_rows": "…", "target_plan_cost": "…" },
  "confidence": { "score": 0.95, "model_score": 0.95, "threshold": 0.7,
                  "reasons": ["model self-reported 0.95", "final 0.95 vs threshold 0.70 -> auto-run"] },
  "result": { "columns": ["category", "revenue"],
              "rows": [["electronics", 10914477.04], ["books", 9133010.42], ["home", 7706921.26]],
              "row_count": 5, "truncated": false, "duration_ms": "…" }
}
```

### Low-confidence flow

```bash
# 1. Vague question → status "needs_confirmation", with the SQL and assumptions to review
curl -s localhost:8000/query -H 'content-type: application/json' \
  -d '{"question": "recent customers by country"}' | jq '{status, executed_sql, assumptions, confidence, confirmation_token}'

# 2. Looks right? Confirm with the token (single use, expires after 10 minutes)
curl -s localhost:8000/query/confirm -H 'content-type: application/json' -d '{"token": "<token>"}'
```

## API

| Method | Path | Body | Returns |
|--------|------|------|---------|
| `POST` | `/query` | `{"question": "..."}` | `status`: `executed`, `needs_confirmation`, `rejected`, `unanswerable`, or `error` |
| `POST` | `/query/confirm` | `{"token": "..."}` | Runs the stored query; `404` if the token is unknown, used, or expired |
| `POST` | `/validate` | `{"sql": "..."}` | Guardrail report for any SQL; never executes it |
| `GET` | `/schema` | | Tables and the schema text the model sees |
| `GET` | `/health` | | `{"status": "ok"}` |

## Configuration

All settings are environment variables with the `T2SQL_` prefix (see [`.env.example`](.env.example)):

| Variable | Default | Meaning |
|----------|---------|---------|
| `T2SQL_DATABASE_URL` | local `shop` | Target database (use a read-only role) |
| `T2SQL_SANDBOX_DATABASE_URL` | local `shop_sandbox` | Sandbox copy; if unset, the dry run uses the target |
| `T2SQL_ANTHROPIC_MODEL` | `claude-opus-5-5` | Claude model |
| `T2SQL_EFFORT` | `medium` | `low` … `max`; higher is slower but more careful |
| `T2SQL_USE_REFUSAL_FALLBACK` | `true` | Server-side refusal fallback (Claude API only; set to `false` on Bedrock/Vertex/Foundry) |
| `T2SQL_CONFIDENCE_THRESHOLD` | `0.7` | Below this, the user must confirm |
| `T2SQL_MAX_ROWS` | `500` | Rows returned, and the `LIMIT` cap |
| `T2SQL_STATEMENT_TIMEOUT_MS` | `5000` | Per-query timeout |
| `T2SQL_MAX_PLAN_COST` | `5e6` | `EXPLAIN` cost ceiling on the target |
| `T2SQL_MAX_REPAIRS` | `1` | Fix-up round trips after a sandbox error |

## Tests

```bash
uv run pytest -m "not integration"   # guardrail corpus, confidence, API flow (no DB, no API key)
uv run pytest                        # + integration tests against docker compose Postgres
```

* **Guardrails:** a parametrised list of attacks (writes, writable CTEs, stacked statements,
  locking, `SELECT INTO`, `pg_*`/`lo_*`/`dblink`, system catalogs, cross-database references) and
  a list of legitimate queries that must still pass.
* **API flow:** uses a fake model and fake databases, so it needs no network or API key.
* **Integration:** literals such as `'%a%'` and `':x'` survive execution unchanged, writes fail at
  the database even when the guardrails are bypassed, the timeout fires, and introspection works.

CI runs all of the above against a Postgres service container. CI never calls Claude.

## Using your own database

1. Create a SELECT-only role for the app, modelled on [`db/init/10_setup.sh`](db/init/10_setup.sh).
2. Add `COMMENT ON COLUMN` notes for codes and enums. The model reads them.
3. Point `T2SQL_DATABASE_URL` at the database. For the sandbox, point
   `T2SQL_SANDBOX_DATABASE_URL` at a small copy, staging, or a replica.

## Limitations

* Pending confirmations are kept in memory in a single process. Use Redis or a table when running
  several workers.
* The schema allowlist applies to the whole schema. For row-level or column-level restrictions,
  use Postgres views and grants on the read-only role.
* The confidence score is a heuristic for routing questions to a human. It is not a calibrated
  probability.
* There is no authentication on the API. Put it behind your own auth before exposing it.

## License

MIT
