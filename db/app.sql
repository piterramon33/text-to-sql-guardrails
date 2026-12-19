-- State the app itself keeps: queries waiting for the user to confirm them.
--
-- This lives in its own database (t2sql_app), never in the database the model queries.
-- There, introspection would show the table to the model, and model-written SQL could read
-- other people's pending questions and SQL. The read-only role cannot even connect here.

CREATE TABLE pending_confirmations (
    token_hash  bytea       PRIMARY KEY,  -- SHA-256 of the token; the token itself is never stored
    payload     jsonb       NOT NULL,     -- question, SQL, guardrail and confidence reports
    expires_at  timestamptz NOT NULL
);

CREATE INDEX pending_confirmations_expires_at ON pending_confirmations (expires_at);
