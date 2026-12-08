"""Database tables of the email price alerts.

The dashboard writes them (sign-up form, confirmation, manage and unsubscribe pages); the mailer, still
to come, will read them to send the confirmation emails and the alerts themselves. They are created on
first use with CREATE … IF NOT EXISTS: nothing is ever dropped or emptied.

    alert_subscribers   one row per email address, with the secret token of its manage/unsubscribe links
    price_alerts        what to watch (location, grade, quantity) and when to email (one or more rules)
"""

from __future__ import annotations

DROP_DAYS = (1, 7, 30)          # "fallen by X % within …": compared with the price this many days earlier
LOW_DAYS = (15, 30, 60, 90)     # "lowest price of the last … days"
THRESHOLD_RANGE = (1, 1000)     # CHF per 100 L
DROP_PCT_RANGE = (0.1, 50)      # percent
PENDING_DAYS = 7                # an alert not confirmed within this many days is deleted
MAX_ALERTS = 20                 # per address
MAX_PENDING = 3                 # unconfirmed alerts per address: caps the confirmation emails one address can get

SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS alert_subscribers (
    id            BIGSERIAL     PRIMARY KEY,
    email         TEXT          NOT NULL UNIQUE,         -- lower-cased
    lang          TEXT          NOT NULL DEFAULT 'fr',   -- language of the emails: fr, en
    token         TEXT          NOT NULL UNIQUE,         -- secret of the manage and unsubscribe links
    created_at    TIMESTAMPTZ   NOT NULL DEFAULT now(),
    confirmed_at  TIMESTAMPTZ                            -- first confirmation link used (double opt-in)
);

CREATE TABLE IF NOT EXISTS price_alerts (
    id             BIGSERIAL     PRIMARY KEY,
    subscriber_id  BIGINT        NOT NULL REFERENCES alert_subscribers (id) ON DELETE CASCADE,
    postal_code    TEXT          NOT NULL,
    locality       TEXT          NOT NULL,
    product        TEXT,                     -- Eco, Premium; NULL = any grade (the cheapest offer)
    quantity_l     INTEGER       NOT NULL,
    threshold_chf  NUMERIC(8,2),             -- rule 1: price per 100 L at or below this
    drop_pct       NUMERIC(4,1),             -- rule 2: price fallen by at least this many percent…
    drop_days      SMALLINT,                 --         …compared with this many days earlier
    low_days       SMALLINT,                 -- rule 3: lowest price of the last N days
    confirm_token  TEXT          NOT NULL UNIQUE,   -- secret of the confirmation link
    created_at     TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ   NOT NULL DEFAULT now(),
    confirmed_at   TIMESTAMPTZ,              -- NULL = pending: nothing is sent but the confirmation email
    CONSTRAINT price_alerts_one_rule  CHECK (threshold_chf IS NOT NULL OR drop_pct IS NOT NULL OR low_days IS NOT NULL),
    CONSTRAINT price_alerts_drop_pair CHECK ((drop_pct IS NULL) = (drop_days IS NULL)),
    CONSTRAINT price_alerts_threshold CHECK (threshold_chf BETWEEN {THRESHOLD_RANGE[0]} AND {THRESHOLD_RANGE[1]}),
    CONSTRAINT price_alerts_drop_pct  CHECK (drop_pct BETWEEN {DROP_PCT_RANGE[0]} AND {DROP_PCT_RANGE[1]}),
    CONSTRAINT price_alerts_drop_days CHECK (drop_days IN ({", ".join(map(str, DROP_DAYS))})),
    CONSTRAINT price_alerts_low_days  CHECK (low_days IN ({", ".join(map(str, LOW_DAYS))}))
);
CREATE INDEX IF NOT EXISTS price_alerts_subscriber_idx ON price_alerts (subscriber_id);
-- The mailer's question after each run: which confirmed alerts watch this location and quantity?
CREATE INDEX IF NOT EXISTS price_alerts_watch_idx
    ON price_alerts (postal_code, locality, quantity_l) WHERE confirmed_at IS NOT NULL;
"""

# Unconfirmed alerts past their deadline, then addresses never confirmed that no longer have any alert:
# an address nobody confirmed doesn't stay in the database.
PURGE_SQL = f"""
DELETE FROM price_alerts
 WHERE confirmed_at IS NULL AND created_at < now() - interval '{PENDING_DAYS} days';
DELETE FROM alert_subscribers s
 WHERE confirmed_at IS NULL AND NOT EXISTS (SELECT 1 FROM price_alerts a WHERE a.subscriber_id = s.id);
"""


def ensure_schema(conn) -> None:
    """Create the tables if missing. The advisory lock keeps two processes starting together
    (gunicorn workers) from racing on CREATE TABLE IF NOT EXISTS, which Postgres doesn't serialise."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('mazout.alert_schema'))")
        conn.execute(SCHEMA_SQL)


def purge_expired(conn) -> None:
    conn.execute(PURGE_SQL)
