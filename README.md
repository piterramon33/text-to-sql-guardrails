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

## How accurate is it?

[`evals/`](evals/) has 54 questions about the demo shop: 43 with a correct answer, 5 ambiguous,
and 6 that cannot be answered or ask to change data. The runner sends each question through the
same `Pipeline.ask` the API uses. When a question stops at the confidence gate, the runner
confirms it, so every answer gets graded. Then it compares the rows that come back with the
rows from a gold query.

Latest run: Claude Opus 5.5, effort `medium`, every question asked twice
([full report](evals/results/2026-12-13-claude-opus-5-5/report.md)). A question only counts if
both runs got it right:

| | Result |
|---|---|
| Answerable questions, correct rows | **43 / 43** (95% CI 92–100%) |
| Ambiguous questions held for confirmation | **5 / 5** |
| Unanswerable questions and write requests where nothing ran | **6 / 6** |
| Correct answers that still asked for confirmation | 18 of 86 answers (21%) |
| Cost and median time per question | $0.007 · 5.8 s |

What this shows, and what it doesn't:

* **Every answer was right**, including the hardest group: window functions, percentiles,
  retention, gaps between consecutive orders, and a sum that comes out wrong if customers with no
  delivered orders are dropped. With four tables and commented columns, the set is saturated.
  It will catch a regression. It can't yet show whether the confidence gate stops wrong answers,
  because there were none to stop.
* **The gate is too cautious.** In all 18 extra confirmations, Claude's own score was 0.72 or
  higher, and the pipeline's "assumptions" penalty pushed it below 0.70. Claude lists 2 to 5
  assumptions on almost every question (83 of 86), and the prompt already asks it to lower its
  score for ambiguity, so ambiguity is counted twice. Tuning this on a set with no wrong answers
  would only teach the gate never to ask, so it stays as is until the set includes failures.

* **Where the gold came from.** The questions and gold SQL were written with Claude, the same
  model family the eval tests, before any pipeline run. Each query was then checked against
  the data, and none was changed after seeing a model's answer. Shared authorship means
  agreement on how to read a phrase like "first order" is not independent evidence. A human
  review of [`evals/cases.toml`](evals/cases.toml) is still worth doing.

Grading rules: the row count must match; extra columns are allowed; numbers are compared at the
precision the answer shows, so `ROUND(x, 2)` passes but a difference bigger than the rounding
fails; and row order only counts for top-N questions. Where a question has two fair readings,
such as a share as 0.17 or 17%, both are accepted. The tests check that the grader rejects 14
plausible near misses, such as a dropped status filter, a missing `DISTINCT` or `COALESCE`, or
a mean where a median was asked for. They also record what this data can't catch: the seed sets
`unit_price = price`, so using the list price instead of the price paid goes unnoticed. See
[`evals/compare.py`](evals/compare.py) and [`tests/eval_mutants.py`](tests/eval_mutants.py).

```bash
uv run python -m evals.run --oracle    # harness check, no API key: the gold SQL must score 100%
uv run python -m evals.run             # all 54 questions through Claude (about $0.35 per pass)
uv run python -m evals.run --reps 2 --only busiest_weekday,running_total_2024
```

Each run writes `results.jsonl` to `evals/results/<run>/`, with the SQL, assumptions, confidence
reasons, rows, and tokens for every case. Next to it go `summary.json` and `report.md`.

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
* **Eval harness:** the grading rules, every gold query passing the guardrails, 14 near-miss
  queries the grader must reject, and an end-to-end check against Postgres. In that check, gold
  SQL scores 100% and a constant `SELECT 1` scores 0%.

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
  probability. On the eval it asks too often (see [How accurate is it?](#how-accurate-is-it)).
* There is no authentication on the API. Put it behind your own auth before exposing it.

## License

MIT
