-- DSE AI Stock Bot API schema, PostgreSQL.
-- Timestamps are TIMESTAMPTZ. No foreign keys (mirrors the
-- TenderBD prototype); indexes on user_id columns.
-- digest_log dedupe: one row per (user, run_date, channel, kind),
-- so a retried run never double-sends either digest.

CREATE TABLE IF NOT EXISTS users (
    id                  SERIAL PRIMARY KEY,
    email               TEXT NOT NULL UNIQUE,
    password_hash       TEXT NOT NULL,
    email_verified      BOOLEAN NOT NULL DEFAULT false,
    whatsapp_number     TEXT,
    whatsapp_opt_in     BOOLEAN NOT NULL DEFAULT false,
    subscription_status TEXT NOT NULL DEFAULT 'trial',
    trial_ends_at       TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_users_email ON users (email);

CREATE TABLE IF NOT EXISTS sessions (
    token       TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL,
    expires_at  TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions (user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions (expires_at);

CREATE TABLE IF NOT EXISTS email_verifications (
    token       TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL,
    expires_at  TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS password_resets (
    token       TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL,
    expires_at  TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS sign_in_attempts (
    email               TEXT PRIMARY KEY,
    fail_count          INTEGER NOT NULL DEFAULT 0,
    window_started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    locked_until        TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS holdings (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL,
    symbol      TEXT NOT NULL,
    quantity    NUMERIC NOT NULL,
    buy_price   NUMERIC NOT NULL DEFAULT 0,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, symbol)
);

CREATE INDEX IF NOT EXISTS idx_holdings_user_id ON holdings (user_id);

CREATE TABLE IF NOT EXISTS digest_log (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL,
    run_date    DATE NOT NULL,
    channel     TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'morning',
    status      TEXT NOT NULL DEFAULT 'pending',
    detail      TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, run_date, channel, kind)
);

CREATE INDEX IF NOT EXISTS idx_digest_log_user_id ON digest_log (user_id);

CREATE TABLE IF NOT EXISTS holding_signals (
    user_id     INTEGER NOT NULL,
    symbol      TEXT NOT NULL,
    date        DATE NOT NULL,
    close       NUMERIC,
    score       INTEGER,
    signal      TEXT,
    PRIMARY KEY (user_id, symbol, date)
);

CREATE INDEX IF NOT EXISTS idx_holding_signals_user_id
    ON holding_signals (user_id);

CREATE TABLE IF NOT EXISTS payment_submissions (
    id              SERIAL PRIMARY KEY,
    user_id         INTEGER NOT NULL,
    bkash_number    TEXT,
    trx_id          TEXT NOT NULL,
    amount          NUMERIC,
    status          TEXT NOT NULL DEFAULT 'pending',
    submitted_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    reviewed_at     TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_payments_user_id
    ON payment_submissions (user_id);
CREATE INDEX IF NOT EXISTS idx_payments_status
    ON payment_submissions (status);
