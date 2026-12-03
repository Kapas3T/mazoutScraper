"""Hourly heating-oil (mazout) price scraper for Switzerland.

Asks every enabled source (see sources/) for its prices at each configured postcode and
quantity, then stores all offers of the run with one shared timestamp.

Usage:
    python scraper.py                     # run forever, once per SCRAPE_INTERVAL_MINUTES
    python scraper.py --once              # single run, then exit
    python scraper.py --once --dry-run    # print offers, don't touch the database
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from datetime import datetime, timezone

from common import Offer, env_list, resolve_location
from sources import REGISTRY

log = logging.getLogger("mazout-scraper")

LOCATIONS = [resolve_location(entry) for entry in env_list("LOCATIONS", "1003,1201,1700,2000")]
QUANTITIES = [int(q) for q in env_list("QUANTITIES", "1500,3000,5000")]
SOURCES = env_list("SOURCES", ",".join(REGISTRY))
INTERVAL_MINUTES = int(os.getenv("SCRAPE_INTERVAL_MINUTES", "60"))
RUN_ON_START = os.getenv("RUN_ON_START", "true").lower() in ("1", "true", "yes")
# Empty = use the standard PGHOST/PGPORT/PGDATABASE/PGUSER/PGPASSWORD variables (set by docker-compose).
DATABASE_URL = os.getenv("DATABASE_URL", "")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS offers (
    id              BIGSERIAL     PRIMARY KEY,
    scraped_at      TIMESTAMPTZ   NOT NULL,   -- time of the measurement, shared by the whole run
    source          TEXT          NOT NULL,   -- module that produced the row: migrol, roy
    vendor          TEXT          NOT NULL,
    product         TEXT          NOT NULL,   -- normalised grade: Eco Plus, Greenlife
    quantity_l      INTEGER       NOT NULL,   -- order size the price was quoted for
    postal_code     TEXT          NOT NULL,   -- Swiss NPA
    locality        TEXT          NOT NULL,
    price_chf_100l  NUMERIC(8,2)  NOT NULL,   -- CHF per 100 L, VAT and delivery included
    total_chf       NUMERIC(10,2),            -- CHF for quantity_l
    delivery_by     DATE                      -- latest promised delivery date, when given
);
CREATE INDEX IF NOT EXISTS offers_scraped_at_idx ON offers (scraped_at DESC);
CREATE INDEX IF NOT EXISTS offers_filter_idx
    ON offers (postal_code, locality, product, quantity_l, scraped_at DESC);
"""


# --------------------------------------------------------------------------- scraping

def scrape_all() -> list[Offer]:
    modules = []
    for name in SOURCES:
        if name in REGISTRY:
            modules.append(REGISTRY[name])
        else:
            log.error("Unknown source %r (known: %s)", name, ", ".join(REGISTRY))

    offers: list[Offer] = []
    browser = playwright = None
    try:
        if any(m.NEEDS_BROWSER for m in modules):
            from playwright.sync_api import sync_playwright
            playwright = sync_playwright().start()
            browser = playwright.chromium.launch()
        for module in modules:
            try:
                found = module.fetch(LOCATIONS, QUANTITIES, browser)
                log.info("%s: %d offers in total", module.NAME, len(found))
                offers.extend(found)
            except Exception as exc:          # one broken source must not stop the others
                log.error("%s failed: %s", module.NAME, exc)
    finally:
        if browser:
            browser.close()
        if playwright:
            playwright.stop()
    return offers


# --------------------------------------------------------------------------- storage

def connect_db():
    import psycopg  # imported lazily so --dry-run works without a database driver

    for attempt in range(1, 31):
        try:
            return psycopg.connect(DATABASE_URL)
        except psycopg.OperationalError as exc:
            log.info("Database not ready (attempt %d): %s", attempt, exc)
            time.sleep(2)
    raise RuntimeError("Could not connect to the database")


def ensure_schema() -> None:
    with connect_db() as conn:
        conn.execute(SCHEMA_SQL)


def save(offers: list[Offer], scraped_at: datetime) -> None:
    with connect_db() as conn, conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO offers (scraped_at, source, vendor, product, quantity_l, postal_code, locality,
                                   price_chf_100l, total_chf, delivery_by)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            [(scraped_at, o.source, o.vendor, o.product, o.quantity_l, o.location.postal_code,
              o.location.locality, o.price_chf_100l, o.total_chf, o.delivery_by) for o in offers],
        )


# --------------------------------------------------------------------------- main loop

def run_once(dry_run: bool) -> None:
    scraped_at = datetime.now(timezone.utc).replace(microsecond=0)
    started = time.monotonic()
    offers = scrape_all()
    if dry_run:
        for o in sorted(offers, key=lambda o: (o.location.postal_code, o.product, o.quantity_l, o.price_chf_100l)):
            print(f"{o.location.label:<22} {o.product:<10} {o.quantity_l:>5} L  "
                  f"CHF {o.price_chf_100l:>7}/100 L  total {o.total_chf or '—':>9}  "
                  f"livraison {o.delivery_by or '—'}  {o.vendor} [{o.source}]")
    elif offers:
        save(offers, scraped_at)
    log.info("Run finished: %d offers in %.0fs%s", len(offers), time.monotonic() - started,
             " (dry run, nothing saved)" if dry_run else "")


def seconds_until_next_slot() -> float:
    """Align runs to the clock: with a 60-minute interval, runs happen at hh:00."""
    period = INTERVAL_MINUTES * 60
    return period - (time.time() % period)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--once", action="store_true", help="run a single scrape and exit")
    parser.add_argument("--dry-run", action="store_true", help="print offers instead of saving them")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(message)s")
    log.info("Locations=%s quantities=%s sources=%s interval=%dmin",
             [l.label for l in LOCATIONS], QUANTITIES, SOURCES, INTERVAL_MINUTES)
    for location in LOCATIONS:
        if location.lat is None:
            log.warning("Postcode %s is not in data/ch_postal_codes.csv: distance-based sources will skip it",
                        location.postal_code)

    if not args.dry_run:
        ensure_schema()

    if args.once:
        run_once(args.dry_run)
        return

    first = RUN_ON_START
    while True:
        if not first:
            wait = seconds_until_next_slot()
            log.info("Next run in %d min", round(wait / 60))
            time.sleep(wait)
        first = False
        try:
            run_once(args.dry_run)
        except Exception:
            log.exception("Run failed; will retry at the next slot")


if __name__ == "__main__":
    main()
