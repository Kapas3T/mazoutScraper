-- Runs once, when the Postgres volume is first created.

CREATE TABLE IF NOT EXISTS prices (
    id             BIGSERIAL     PRIMARY KEY,
    scraped_at     TIMESTAMPTZ   NOT NULL,              -- time of the measurement (one value per run)
    vendor         TEXT          NOT NULL,
    product        TEXT          NOT NULL,              -- e.g. "Mazout Extra", "Mazout H0/H7"
    quantity_l     INTEGER       NOT NULL,              -- order size the price was quoted for
    postal_code    TEXT          NOT NULL,
    locality       TEXT          NOT NULL,
    price_per_l    NUMERIC(8,4)  NOT NULL,              -- EUR per litre, VAT and delivery included
    total_price    NUMERIC(10,2),                       -- EUR for quantity_l
    delivery_days  INTEGER,                             -- working days after order
    source         TEXT          NOT NULL DEFAULT 'mazout.com'
);

CREATE INDEX IF NOT EXISTS prices_scraped_at_idx ON prices (scraped_at DESC);
CREATE INDEX IF NOT EXISTS prices_filter_idx
    ON prices (postal_code, locality, product, quantity_l, scraped_at DESC);
