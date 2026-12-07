#!/usr/bin/env bash
# Creates the target DB (shop) and a smaller sandbox copy (shop_sandbox), loads the schema
# and fictional data into both, and creates a SELECT-only role for the app.
#
# Runs automatically from the postgres image's /docker-entrypoint-initdb.d on first start.
# In CI, run it directly with PGHOST/PGUSER/PGPASSWORD set.
set -euo pipefail

: "${POSTGRES_USER:=${PGUSER:-postgres}}"
: "${READER_PASSWORD:=reader_dev_only}"
SQL_DIR="${SQL_DIR:-/sql}"
PSQL=(psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" -q)

"${PSQL[@]}" --dbname postgres <<-SQL
    CREATE DATABASE shop;
    CREATE DATABASE shop_sandbox;
    CREATE ROLE t2sql_reader LOGIN PASSWORD '${READER_PASSWORD}';
    -- Belt and braces: every session for this role starts read-only with a timeout.
    ALTER ROLE t2sql_reader SET default_transaction_read_only = on;
    ALTER ROLE t2sql_reader SET statement_timeout = '10s';
SQL

load() {
    local db=$1 scale=$2
    "${PSQL[@]}" --dbname "$db" -f "$SQL_DIR/schema.sql"
    "${PSQL[@]}" --dbname "$db" -v scale="$scale" -f "$SQL_DIR/seed.sql"
    "${PSQL[@]}" --dbname "$db" <<-SQL
        REVOKE ALL ON DATABASE $db FROM PUBLIC;
        GRANT CONNECT ON DATABASE $db TO t2sql_reader;
        REVOKE CREATE ON SCHEMA public FROM PUBLIC;
        GRANT USAGE ON SCHEMA public TO t2sql_reader;
        GRANT SELECT ON ALL TABLES IN SCHEMA public TO t2sql_reader;
SQL
    echo "loaded $db (scale=$scale)"
}

load shop "${TARGET_SCALE:-50}"
load shop_sandbox "${SANDBOX_SCALE:-1}"
