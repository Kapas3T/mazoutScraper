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
from pathlib import Path

from common import Offer, env_list, resolve_location
from sources import REGISTRY

try:
    from runwindow import RunWindow
except ImportError:  # running from a checkout: the module lives in ../shared
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))
    from runwindow import RunWindow

log = logging.getLogger("mazout-scraper")

LOCATIONS = [resolve_location(entry) for entry in env_list("LOCATIONS", "1003,1201,1700,2000")]
QUANTITIES = [int(q) for q in env_list("QUANTITIES", "1500,3000,5000")]
SOURCES = env_list("SOURCES", ",".join(REGISTRY))
INTERVAL_MINUTES = int(os.getenv("SCRAPE_INTERVAL_MINUTES", "60"))
RUN_ON_START = os.getenv("RUN_ON_START", "true").lower() in ("1", "true", "yes")
# Runs only happen between START_TIME and END_TIME (local time, both included); default: all day.
# ONLY_INCLUDE_WORKDAYS: no runs on Saturdays and Sundays (vendors don't change their prices then).
WORKDAYS_ONLY = os.getenv("ONLY_INCLUDE_WORKDAYS", "false").lower() in ("1", "true", "yes")
WINDOW = RunWindow(INTERVAL_MINUTES, os.getenv("START_TIME", "00:00"), os.getenv("END_TIME", "23:59"),
                   os.getenv("TZ", "Europe/Zurich"), workdays_only=WORKDAYS_ONLY)
# Empty = use the standard PGHOST/PGPORT/PGDATABASE/PGUSER/PGPASSWORD variables (set by docker-compose).
DATABASE_URL = os.getenv("DATABASE_URL", "")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS offers (
    id              BIGSERIAL     PRIMARY KEY,
    scraped_at      TIMESTAMPTZ   NOT NULL,   -- time of the measurement, shared by the whole run
    source          TEXT          NOT NULL,   -- module that produced the row: migrol, roy, agrola
    vendor          TEXT          NOT NULL,
    product         TEXT          NOT NULL,   -- normalised grade: Eco, Premium
    quantity_l      INTEGER       NOT NULL,   -- order size the price was quoted for
    postal_code     TEXT          NOT NULL,   -- Swiss NPA
    locality        TEXT          NOT NULL,
    price_chf_100l  NUMERIC(8,2)  NOT NULL,   -- CHF per 100 L, VAT and delivery included
    total_chf       NUMERIC(10,2),            -- CHF for quantity_l
    delivery_by     DATE                      -- latest promised delivery date, when given
);
ALTER TABLE offers ADD COLUMN IF NOT EXISTS product_name TEXT;   -- vendor's own name: AGROLA 130…
CREATE INDEX IF NOT EXISTS offers_scraped_at_idx ON offers (scraped_at DESC);
CREATE INDEX IF NOT EXISTS offers_filter_idx
    ON offers (postal_code, locality, product, quantity_l, scraped_at DESC);

-- One line per source and per run: shown on the dashboard ("Sources: Migrol ✓ …, Agrola ✗ …").
CREATE TABLE IF NOT EXISTS source_runs (
    scraped_at  TIMESTAMPTZ  NOT NULL,
    source      TEXT         NOT NULL,
    status      TEXT         NOT NULL,     -- ok | error | disabled
    offers      INTEGER      NOT NULL DEFAULT 0,
    message     TEXT,
    PRIMARY KEY (scraped_at, source)
);
"""


# --------------------------------------------------------------------------- scraping

def scrape_all() -> tuple[list[Offer], list[dict]]:
    """Ask every enabled source for its offers. Also returns one status per known source
    (ok / error / disabled), shown on the dashboard so a silent source is easy to spot."""
    for name in SOURCES:
        if name not in REGISTRY:
            log.error("Unknown source %r (known: %s)", name, ", ".join(REGISTRY))
    modules = [module for name, module in REGISTRY.items() if name in SOURCES]
    statuses = [{"source": name, "status": "disabled", "offers": 0, "message": "not in SOURCES"}
                for name in REGISTRY if name not in SOURCES]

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
                statuses.append({"source": module.NAME, "status": "ok", "offers": len(found), "message": None})
            except Exception as exc:          # one broken source must not stop the others
                log.error("%s failed: %s", module.NAME, exc)
                statuses.append({"source": module.NAME, "status": "error", "offers": 0,
                                 "message": str(exc).splitlines()[0][:300] if str(exc) else type(exc).__name__})
    finally:
        if browser:
            browser.close()
        if playwright:
            playwright.stop()
    return offers, statuses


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


# Product names were "Eco Plus"/"Greenlife" (Migrol's names) before Agrola joined; relabel old rows
# to the vendor-neutral grades. Rows are only renamed, never deleted; a no-op once done.
MIGRATIONS_SQL = """
UPDATE offers SET product = 'Eco'     WHERE product = 'Eco Plus';
UPDATE offers SET product = 'Premium' WHERE product = 'Greenlife';
"""


def ensure_schema() -> None:
    """Create what is missing; never drops or empties anything."""
    with connect_db() as conn:
        conn.execute(SCHEMA_SQL)
        conn.execute(MIGRATIONS_SQL)


def save(offers: list[Offer], statuses: list[dict], scraped_at: datetime) -> None:
    with connect_db() as conn, conn.cursor() as cur:
        if offers:
            cur.executemany(
                """INSERT INTO offers (scraped_at, source, vendor, product, product_name, quantity_l, postal_code,
                                       locality, price_chf_100l, total_chf, delivery_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                [(scraped_at, o.source, o.vendor, o.product, o.product_name, o.quantity_l, o.location.postal_code,
                  o.location.locality, o.price_chf_100l, o.total_chf, o.delivery_by) for o in offers],
            )
        cur.executemany(
            "INSERT INTO source_runs (scraped_at, source, status, offers, message) VALUES (%s, %s, %s, %s, %s)",
            [(scraped_at, st["source"], st["status"], st["offers"], st["message"]) for st in statuses],
        )


def never_collected() -> list[str]:
    """Enabled sources that never completed a run, and postcodes without any price yet:
    what a new .env added. Used to run once at start-up even outside the time window."""
    with connect_db() as conn, conn.cursor() as cur:
        cur.execute("SELECT DISTINCT source FROM source_runs WHERE status = 'ok'")
        done_sources = {row[0] for row in cur.fetchall()}
        cur.execute("SELECT DISTINCT postal_code FROM offers")
        done_codes = {row[0] for row in cur.fetchall()}
    missing = [name for name in SOURCES if name in REGISTRY and name not in done_sources]
    missing += [loc.label for loc in LOCATIONS if loc.postal_code not in done_codes]
    return missing


# --------------------------------------------------------------------------- main loop

def run_once(dry_run: bool) -> None:
    scraped_at = datetime.now(timezone.utc).replace(microsecond=0)
    started = time.monotonic()
    offers, statuses = scrape_all()
    if dry_run:
        for o in sorted(offers, key=lambda o: (o.location.postal_code, o.product, o.quantity_l, o.price_chf_100l)):
            print(f"{o.location.label:<22} {o.product:<10} {o.quantity_l:>5} L  "
                  f"CHF {o.price_chf_100l:>7}/100 L  total {o.total_chf or '—':>9}  "
                  f"livraison {o.delivery_by or '—'}  {o.vendor} [{o.source}]")
        for st in statuses:
            print(f"  source {st['source']:<7} {st['status']:<8} {st['offers']:>3} offers  {st['message'] or ''}")
    else:
        save(offers, statuses, scraped_at)
    log.info("Run finished: %d offers in %.0fs%s", len(offers), time.monotonic() - started,
             " (dry run, nothing saved)" if dry_run else "")


def wait_for_next_run() -> None:
    """Sleep until the next run time: on the clock (hh:00 with a 60-min interval), inside the window."""
    now = datetime.now(timezone.utc)
    next_run = WINDOW.next_after(now)
    wait = (next_run - now).total_seconds()
    log.info("Next run at %s (in %dh%02d)", next_run.strftime("%a %d %b %H:%M"), wait // 3600, wait % 3600 // 60)
    time.sleep(max(0.0, wait))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--once", action="store_true", help="run a single scrape and exit")
    parser.add_argument("--dry-run", action="store_true", help="print offers instead of saving them")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(message)s")
    log.info("Locations=%s quantities=%s sources=%s", [l.label for l in LOCATIONS], QUANTITIES, SOURCES)
    log.info("Schedule: every %d min, %s%s", INTERVAL_MINUTES,
             "all day" if WINDOW.always else f"between {WINDOW.start:%H:%M} and {WINDOW.end:%H:%M} ({WINDOW.tz.key})",
             ", Monday to Friday only" if WINDOW.workdays_only else ", every day")
    for location in LOCATIONS:
        if location.lat is None:
            log.warning("Postcode %s is not in data/ch_postal_codes.csv: distance-based sources will skip it",
                        location.postal_code)

    if not args.dry_run:
        ensure_schema()

    if args.once:
        run_once(args.dry_run)
        return

    # RUN_ON_START: run right away inside the window. Outside it (night, weekend), only
    # when the .env added something never collected yet, so a new source or postcode shows up at once.
    first = RUN_ON_START and WINDOW.contains(datetime.now(timezone.utc))
    if RUN_ON_START and not first and not args.dry_run:
        missing = never_collected()
        if missing:
            log.info("Outside the %s window, but never collected yet: %s -> catch-up run now",
                     WINDOW.label(), ", ".join(missing))
            first = True
        else:
            log.info("Outside the %s window: no run at start-up", WINDOW.label())
    while True:
        if not first:
            wait_for_next_run()
        first = False
        try:
            run_once(args.dry_run)
        except Exception:
            log.exception("Run failed; will retry at the next slot")


if __name__ == "__main__":
    main()
