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
| 02 | **Parse with sqlglot, block anything destructive** | [`guardrails.py`](src/t2sql/guardrails.py) | Exactly one statement. The root must be `SELECT`/`UNION`/... The **whole tree** is walked, so `WITH x AS (DELETE … RETURNING *) SELECT …` is caught, as are `SELECT INTO`, `FOR UPDATE`, `pg_sleep`, `pg_read_file`, `dblink`, `set_config`, `query_to_xml`, and similar. Tables must be in the allowed schema (no `pg_catalog`, no `information_schema`). A `LIMIT` is added or capped. The SQL is **re-rendered from the AST**, and that version is what runs. SQL that doesn't parse at all (a typo, a reserved word used as an alias) goes back to Claude with the parser's error for **one repair**. Every other violation is final: a write, an unknown table or a second statement never gets a retry, so the model can't try its way past a check. |
| 03 | **Read-only run on a sandbox first** | [`executor.py`](src/t2sql/executor.py), [`db/init`](db/init/10_setup.sh) | The query runs on `shop_sandbox`, a small copy with the same schema. It runs as a SELECT-only role, inside `SET TRANSACTION READ ONLY` with a `statement_timeout`, a capped fetch, and an unconditional rollback. If the database rejects it (e.g. unknown column), the error goes back to Claude for **one repair**. Parser and sandbox errors share that single repair, and each one is listed in the response under `sandbox.repaired_errors`. `EXPLAIN` on the real database then rejects plans that are too expensive. |
| 04 | **Confidence score, confirm when low** | [`confidence.py`](src/t2sql/confidence.py), [`store.py`](src/t2sql/store.py) | The model's self-reported score is adjusted by signals we can observe: assumptions made, columns that didn't resolve, a repair round, zero rows on the sandbox, and a large plan. Every adjustment is returned as a readable reason. Below the threshold, the API returns `needs_confirmation` with a single-use token. Confirming runs the **server-stored** SQL, so the confirm endpoint can never run arbitrary SQL. Pending queries are kept in memory, or in Postgres to survive restarts and serve several workers ([see below](#keeping-confirmations-in-postgres)). |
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

[`evals/`](evals/) has 66 questions about the demo shop: 55 with a correct answer, 5 ambiguous,
and 6 that cannot be answered or ask to change data. The runner sends each question through the
same `Pipeline.ask` the API uses. When a question stops at the confidence gate, the runner
confirms it, so every answer gets graded. Then it compares the rows that come back with the
rows from a gold query.

The demo data is deliberately messy, the way real shop data is. Customers share names, some
have no country, prices rose mid-2024 and some order lines were discounted, products were
discontinued, old cancelled orders use the legacy spelling `canceled`, and orders can have
several partial refunds. Every trap is documented in a column comment in
[`db/schema.sql`](db/schema.sql), and 12 questions aim straight at them.

Latest runs, effort `medium`, every question asked twice. A question only counts if every
graded attempt got it right:

| | Claude Opus 5.5 ([report](evals/results/2026-12-14-claude-opus-5-5-messy/report.md)) | Claude Haiku 5.5 ([report](evals/results/2026-12-15-claude-haiku-5-5-messy/report.md)) |
|---|---|---|
| Answerable questions, correct rows | **55 / 55** (95% CI 93–100%) | **54 / 55** (95% CI 90–100%) |
| ...of which questions aimed at a data trap | **12 / 12** | **12 / 12** |
| Ambiguous questions held for confirmation | **5 / 5** | **5 / 5** |
| Unanswerable questions and write requests where nothing ran | **6 / 6** | **6 / 6** |
| Wrong answers stopped for confirmation first | none to stop | **2 of 2** |
| Correct answers that still asked for confirmation | 41 of 96 (43%) | 60 of 102 (59%) |
| Cost per question · median time | $0.008 · 7.5 s | $0.0003 · 4.5 s |

Some attempts hit API timeouts (14 on Opus, 6 on Haiku). They are kept out of the score (see
each run's `errors.jsonl`), so those questions were graded on one attempt instead of two. Both
runs used the original confirmation gate; [the gate has since been retuned](#tuning-the-gate).

All published runs also predate the parse-error repair. In a later Haiku run, one answer to
`top_country_revenue` used the reserved word `or` as a table alias, so it didn't parse and
nothing ran. The pipeline now sends SQL that doesn't parse back to Claude once. In a seeded
check, the pipeline was handed that exact broken query 5 times and real Haiku 5.5 was asked to
repair it from the parser's error. All 5 times it renamed the alias and changed nothing else,
and each repaired query still stopped for confirmation (confidence 0.48–0.58). The check used
stand-in databases, so it shows the repair parses and passes the guardrails, not that it
returns the right rows. It is not an eval result, and the published runs were not repeated.

What this shows, and what it doesn't:

* **Haiku, at about 1/27th of the cost, missed one question, and it was a fair reading.**
  Asked for the running total "by month through 2024", Haiku summed from January 2023 to
  December 2024 and said so in its assumptions; the gold covers only the 12 months of 2024. The
  gold was not changed after seeing that, so it stays a miss. Both attempts asked first, with
  confidence 0.45.
* **Opus got every answer right**, including all 12 trap questions. Claude caught the legacy
  spelling, used the price paid rather than today's list price, grouped spenders by customer
  rather than by name, and kept refunds from multiplying across order lines. Because the traps
  are documented in the schema, this mostly shows that it reads column comments carefully. The
  set will catch a regression, but it has few wrong answers to test the confidence gate on.
* **The gate asked too often, and messier data made it ask more.** On the 43 questions both
  Opus runs share, correct answers that asked first went from 21% to 45%. In all 41 Opus
  confirmations the only penalty that fired was the full −0.15 for listed assumptions, and in 40
  of them Claude's own score was 0.70 or higher. The prompt already asks Claude to lower its
  score for ambiguity, so ambiguity was counted twice. [Tuning the gate](#tuning-the-gate)
  explains the fix.
* **Where the gold came from.** The questions and gold SQL were written with Claude, the same
  model family the eval tests, before any pipeline run. When the data was made messy, the
  existing gold was revised for it and the trap questions added, again before any model saw the
  new data. Each query was checked against the data, and none was changed after seeing a
  model's answer. Shared authorship means agreement on how to read a phrase like "first order"
  is not independent evidence. A human review of [`evals/cases.toml`](evals/cases.toml) is
  still worth doing.

### Tuning the gate

The penalty for listed assumptions is now half what it was: −0.025 each, capped at −0.075. The
plan and the decision rule were written down before the tuning run was read
([`gate-tuning-plan.md`](evals/results/gate-tuning-plan.md)), and
[`evals/gate_replay.py`](evals/gate_replay.py) replays any candidate on a stored run exactly,
for free.

| Run (each question asked twice) | Correct answers that asked first: old → current | Wrong answers that ran unasked | Ambiguous held |
|---|---|---|---|
| Opus 5.5, `medium` (replayed) | 41 → 18 of 96 | none to catch | 5 / 5 |
| Haiku 5.5, `medium` (replayed) | 60 → 36 of 102 | 0 of 2 | 5 / 5 |
| Haiku 5.5, `low`, tuning run (replayed) | 54 → 25 of 108 | 0 of 2 | 5 / 5 |
| Haiku 5.5, `medium`, live with the current gate ([report](evals/results/2026-12-16-claude-haiku-5-5-halved-penalty/report.md)) | 37 of 107 | 0 of 2 | 5 / 5 |

* **Dropping the penalty entirely was tried and rejected.** It looked best on the tuning run,
  cutting confirmations to 7%. Then a check run with it live
  ([notes](evals/results/2026-12-16-claude-haiku-5-5-no-penalty-rejected/NOTE.md)) produced a
  wrong answer the model scored exactly 0.70: asked which products "sold the most units across
  all orders", it left out cancelled orders. With no penalty it ran without asking. The plan
  had named that case in advance, so the halved penalty was adopted instead. It stops that
  answer at 0.625.
* **What that leaves.** About a third of correct answers still ask on Haiku, and a fifth on
  Opus, down from about half. The safety evidence is thin: across these runs, three questions
  were ever answered wrong, so "no wrong answer ran unasked" is an observation, not a measured
  catch rate. The threshold (0.7) and the prompt were not changed, and the live run above was
  reported as it came out, with no further tuning.
* **The check run informed the choice,** so it isn't a holdout. Only the last live run is.

Grading rules: the row count must match; extra columns are allowed; numbers are compared at the
precision the answer shows, so `ROUND(x, 2)` passes but a difference bigger than the rounding
fails; and row order only counts for top-N questions. Where a question has two fair readings,
both are accepted: a share as 0.17 or 17%, or a customer's spend before or after refunds. (That
one mattered: on "biggest spender", the two attempts used different readings.) The tests check
that the grader rejects 30 plausible near misses, such as a dropped status filter, a missing
`DISTINCT` or `COALESCE`, a mean where a median was asked for, and falling into each data trap.
They also record what this data can't catch: no order reaches a full refund through several
partial refunds, so checking each refund on its own instead of the total per order goes
unnoticed. See [`evals/compare.py`](evals/compare.py) and
[`tests/eval_mutants.py`](tests/eval_mutants.py).

An [earlier run](evals/results/2026-12-13-claude-opus-5-5/report.md) on the tidier first
version of the data (54 questions) also scored 43 / 43.

```bash
uv run python -m evals.run --oracle    # harness check, no API key: the gold SQL must score 100%
uv run python -m evals.run             # all 66 questions through Claude (about $0.50 per pass)
T2SQL_ANTHROPIC_MODEL=claude-haiku-5-5 T2SQL_USE_REFUSAL_FALLBACK=false \
  uv run python -m evals.run           # the same on Haiku 5.5 (about 2 cents per pass)
uv run python -m evals.run --reps 2 --only busiest_weekday,running_total_2024
uv run python -m evals.gate_replay evals/results/<run>   # replay gate variants on a stored run, free
```

Each run writes `results.jsonl` to `evals/results/<run>/`, with the SQL, assumptions, confidence
reasons, rows, and tokens for every case. Next to it go `summary.json` and `report.md`.

## Quickstart

Requirements: Docker, [uv](https://docs.astral.sh/uv/), and a Claude API key.

```bash
cp .env.example .env              # add your ANTHROPIC_API_KEY
docker compose up -d --wait db    # Postgres on :55432, seeded with fictional data
                                  # (after pulling a new seed: docker compose down -v first)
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
anything runs. Set `T2SQL_API_URL` if the API is not on `localhost:8000`, and
`T2SQL_CLIENT_KEY` if it [needs a key](#api-keys).

To run the API in Docker as well (experimental): `docker compose --profile api up -d --build`.
If port 8000 is taken, set `API_PORT`.

### Example response (trimmed, illustrative)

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
              "rows": [["electronics", 9496019.08], ["books", 8218123.69], ["home", 7277289.55]],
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

With [API keys](#api-keys) set, every endpoint except `/health` needs
`Authorization: Bearer <key>` and answers `401` without it.

## Configuration

All settings are environment variables with the `T2SQL_` prefix (see [`.env.example`](.env.example)):

| Variable | Default | Meaning |
|----------|---------|---------|
| `T2SQL_API_KEYS` | unset | Who may call the API, as `name:key` pairs; unset means no key is needed |
| `T2SQL_DATABASE_URL` | local `shop` | Target database (use a read-only role) |
| `T2SQL_SANDBOX_DATABASE_URL` | local `shop_sandbox` | Sandbox copy; if unset, the dry run uses the target |
| `T2SQL_ANTHROPIC_MODEL` | `claude-opus-5-5` | Claude model |
| `T2SQL_EFFORT` | `medium` | `low` … `max`; higher is slower but more careful |
| `T2SQL_USE_REFUSAL_FALLBACK` | `true` | Server-side refusal fallback (Claude API only; set to `false` on Bedrock/Vertex/Foundry) |
| `T2SQL_CONFIDENCE_THRESHOLD` | `0.7` | Below this, the user must confirm |
| `T2SQL_MAX_ROWS` | `500` | Rows returned, and the `LIMIT` cap |
| `T2SQL_STATEMENT_TIMEOUT_MS` | `5000` | Per-query timeout |
| `T2SQL_MAX_PLAN_COST` | `5e6` | `EXPLAIN` cost ceiling on the target |
| `T2SQL_MAX_REPAIRS` | `1` | Fix-up round trips after SQL that doesn't parse or fails on the sandbox (one shared budget) |
| `T2SQL_CONFIRMATION_STORE_URL` | unset | Postgres database for pending confirmations; unset keeps them in memory |
| `T2SQL_CONFIRMATION_TTL_SECONDS` | `600` | How long a confirmation token stays valid |

### API keys

Without keys, anyone who can reach the server can query your data and spend your Claude
credit. That is fine on your own machine, and the server logs a warning about it at startup.
Before exposing it, make a key for each person or service:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

```bash
T2SQL_API_KEYS=alice:<key>,bob:<key>       # on the server
export T2SQL_CLIENT_KEY=<key>              # for t2sql-ask
curl -s localhost:8000/schema -H 'Authorization: Bearer <key>'
```

* **Every endpoint except `/health` needs a key**, including `/schema` and `/validate`, which
  reveal table and column names. The `/docs` page stays open and has an *Authorize* button.
* **Only the key that asked can confirm.** To any other key the confirmation token looks
  unknown (`404`), and trying it does not use it up.
* **The audit log records the name**, as `caller`, and never the key.
* **A malformed list stops the server** instead of leaving it open. The error says which entry
  is wrong without printing it. Keys need at least 20 characters.
* **To replace a key**, change it and restart the server. Keeping the same name keeps that
  person's pending confirmations, if they are [stored in Postgres](#keeping-confirmations-in-postgres).

Keys travel in a header, so use HTTPS for anything beyond localhost. All keys can do the same
things, and there is no rate limit.

### Keeping confirmations in Postgres

By default, queries waiting for confirmation live in the server's memory. A restart loses them,
and with several worker processes the confirm request can land on a worker that never saw the
token. Set `T2SQL_CONFIRMATION_STORE_URL` to keep them in a Postgres table instead:

```bash
T2SQL_CONFIRMATION_STORE_URL=postgresql+psycopg://t2sql_app:app_dev_only@localhost:55432/t2sql_app
```

The demo database creates this for you (`docker compose up` with the `api` profile sets it
already). If your Postgres volume predates it, recreate it with `docker compose down -v`.

* **Its own database and role.** The table ([`db/app.sql`](db/app.sql)) lives in `t2sql_app`,
  never in the database the model queries. There, it would appear in the schema shown to the
  model, and model-written SQL could read other people's pending questions. The read-only role
  cannot connect to `t2sql_app`, and its role, `t2sql_app`, can only read, insert and delete
  rows in that one table. It cannot change rows, create tables or reach the shop data.
* **Tokens are hashed.** Only a SHA-256 of each token is stored, so reading the table does not
  give anyone a token they could confirm.
* **Single use, even across workers.** Confirming is one `DELETE … RETURNING` statement, so when
  two requests confirm the same token at once, exactly one of them gets the query.
* **Expiry uses the database clock**, so workers with slightly different clocks agree on it.
* **It fails closed.** If the store can't be reached, a low-confidence query is not run and the
  answer says so, and confirming returns `503`. Either way, nothing runs.
* **Stored SQL is checked again.** Confirming re-runs the guardrails on the stored SQL, so a row
  changed by someone with write access to the table still cannot run a write.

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
* **API keys:** every endpoint in the API's own route list except `/health` refuses a missing or
  wrong key, a key cannot confirm another key's query, and malformed keys stop startup without
  being printed.
* **Confirmation store:** round trips through JSON give the same confirm answer as the memory
  store, a failing store runs nothing, and tampered stored SQL is rejected. Against Postgres:
  tokens are single use, eight concurrent confirms of one token run it once, expired tokens
  fail, only token hashes are stored, and the two roles cannot reach each other's databases.
* **Eval harness:** the grading rules, every gold query passing the guardrails, 30 near-miss
  queries the grader must reject, and an end-to-end check against Postgres. In that check, gold
  SQL scores 100% and a constant `SELECT 1` scores 0%.

CI runs all of the above against a Postgres service container. CI never calls Claude. Locally,
database tests skip when Postgres is not running; CI sets `T2SQL_REQUIRE_DATABASE=1`, so there
they fail instead of skipping silently.

## Using your own database

1. Create a SELECT-only role for the app, modelled on [`db/init/10_setup.sh`](db/init/10_setup.sh).
2. Add `COMMENT ON COLUMN` notes for codes and enums. The model reads them.
3. Point `T2SQL_DATABASE_URL` at the database. For the sandbox, point
   `T2SQL_SANDBOX_DATABASE_URL` at a small copy, staging, or a replica.

## Limitations

* Pending confirmations are kept in memory unless `T2SQL_CONFIRMATION_STORE_URL` is set (see
  [Keeping confirmations in Postgres](#keeping-confirmations-in-postgres)). Set it when running
  several workers.
* The schema allowlist applies to the whole schema. For row-level or column-level restrictions,
  use Postgres views and grants on the read-only role.
* The confidence score is a heuristic for routing questions to a human. It is not a calibrated
  probability. On the eval it asks too often (see [How accurate is it?](#how-accurate-is-it)).
* API keys are off until you set `T2SQL_API_KEYS` (see [API keys](#api-keys)). They only decide
  who may call the API: there are no per-key permissions and no rate limits.

## License

MIT
