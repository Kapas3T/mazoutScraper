"""Hourly heating-oil (mazout) price scraper.

Opens the public comparison pages of mazout.com in a headless browser, the same
way a visitor would, and records every vendor offer it finds: vendor, product,
quantity, price per litre, total price and delivery delay.

Usage:
    python scraper.py            # run forever, once per SCRAPE_INTERVAL_MINUTES
    python scraper.py --once     # single run, then exit
    python scraper.py --once --dry-run   # print offers, don't touch the database
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from playwright.sync_api import Browser, Page, sync_playwright

BASE_URL = "https://mazout.com"
HOME_URL = f"{BASE_URL}/belgique"  # French site; the parser relies on French labels.

log = logging.getLogger("mazout-scraper")


# --------------------------------------------------------------------------- config

def env_list(name: str, default: str) -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


LOCATIONS = env_list("LOCATIONS", "1000")          # postal codes, or "4000 Liège" for an exact locality
QUANTITIES = [int(q) for q in env_list("QUANTITIES", "500,1000,2000")]
PRODUCTS = env_list("PRODUCTS", "")                # empty = every product offered for the location
INTERVAL_MINUTES = int(os.getenv("SCRAPE_INTERVAL_MINUTES", "60"))
RUN_ON_START = os.getenv("RUN_ON_START", "true").lower() in ("1", "true", "yes")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://mazout:mazout@localhost:5432/mazout")
PAGE_TIMEOUT_MS = int(os.getenv("PAGE_TIMEOUT_SECONDS", "45")) * 1000
PAUSE_BETWEEN_PAGES_S = float(os.getenv("PAUSE_BETWEEN_PAGES_SECONDS", "2"))


# --------------------------------------------------------------------------- parsing

@dataclass
class Offer:
    vendor: str
    product: str
    quantity_l: int
    postal_code: str
    locality: str
    price_per_l: Decimal
    total_price: Decimal | None
    delivery_days: int | None


def parse_euro(text: str | None) -> Decimal | None:
    """'1 275,00 €' -> Decimal('1275.00'); '1,2750 €/L' -> Decimal('1.2750')."""
    if not text:
        return None
    digits = re.sub(r"[^\d,]", "", text.split("€")[0]).replace(",", ".")
    return Decimal(digits) if digits else None


def parse_days(text: str | None) -> int | None:
    match = re.search(r"(\d+)\s*jours?", text or "")
    return int(match.group(1)) if match else None


def split_location(label: str) -> tuple[str, str]:
    """'1000 Bruxelles' -> ('1000', 'Bruxelles')."""
    match = re.match(r"\s*(\d{4})\s+(.*)", label)
    return (match.group(1), match.group(2).strip()) if match else (label.strip(), "")


# Runs in the page: read each rendered offer card.
EXTRACT_CARDS_JS = """
() => [...document.querySelectorAll('article.OfferCard')].map(card => ({
    vendor:   card.querySelector('.InfoContentTitle')?.innerText
              || card.querySelector('img.SupplierLogo')?.alt?.replace(/^Logo\\s*-\\s*/, ''),
    perLiter: card.querySelector('.ProductPricePerLiter li')?.innerText,
    total:    card.querySelector('.HeaderPrice')?.innerText,
    delivery: card.querySelector('p.summary-1')?.innerText,
}))
"""

# Runs in the page: true once the result header shows "N offre(s)" (not "Recherche…").
RESULTS_READY_JS = """
() => {
    const h = document.querySelector('h2[class*="Subtitle"]');
    if (!h || !/^\\s*\\d+\\s+offres?\\s*$/i.test(h.innerText)) return false;
    const expected = parseInt(h.innerText, 10);
    return document.querySelectorAll('article.OfferCard').length >= expected;
}
"""


# --------------------------------------------------------------------------- browsing

def pick_option(page: Page, wanted: str) -> str:
    """Click the react-select option that best matches `wanted`, return its label."""
    options = page.locator(".react-select__option")
    options.first.wait_for(timeout=PAGE_TIMEOUT_MS)
    labels = [label.strip() for label in options.all_inner_texts()]
    wanted_cf = wanted.casefold()
    index = next((i for i, l in enumerate(labels) if l.casefold() == wanted_cf), None)
    if index is None:
        index = next((i for i, l in enumerate(labels) if l.casefold().startswith(wanted_cf)), 0)
    options.nth(index).click()
    return labels[index]


def new_page(browser: Browser) -> Page:
    """A page in a fresh context: the site remembers the last search in sessionStorage,
    which pre-fills the form and breaks the next search, so never reuse a context."""
    context = browser.new_context(locale="fr-BE", viewport={"width": 1280, "height": 900})
    context.set_default_timeout(PAGE_TIMEOUT_MS)
    return context.new_page()


def open_search(page: Page, location: str) -> tuple[str, list[str]]:
    """Load the home page and choose the location; return (location label, product labels)."""
    page.goto(HOME_URL, wait_until="networkidle")
    page.click("#area-main")
    # The site's search matches a postal code OR a name, not "4000 Liège": type the
    # postal code, then pick the exact "4000 Liège" entry from the suggestions.
    postal_code, _ = split_location(location)
    page.keyboard.type(postal_code if postal_code.isdigit() else location, delay=60)
    location_label = pick_option(page, location)

    page.click("#product-main")
    page.locator(".react-select__option").first.wait_for(timeout=PAGE_TIMEOUT_MS)
    products = [p.strip() for p in page.locator(".react-select__option").all_inner_texts()]
    page.keyboard.press("Escape")
    return location_label, products


def offers_url_for(page: Page, location: str, product: str) -> tuple[str, str]:
    """Submit the search form for one location/product and return (location label, offers URL).

    The site's product and area ids differ per region, so we let its own form
    resolve them instead of hard-coding ids.
    """
    location_label, _ = open_search(page, location)
    page.click("#product-main")
    pick_option(page, product)
    page.click("button[type=submit]")
    page.wait_for_url("**/offers?**", timeout=PAGE_TIMEOUT_MS)
    return location_label, page.url


def with_quantity(url: str, quantity: int) -> str:
    parts = urlparse(url)
    query = {k: v[0] for k, v in parse_qs(parts.query).items()}
    query.update({"for": str(quantity), "by": "quantity"})
    return urlunparse(parts._replace(query=urlencode(query)))


def read_offers(page: Page, url: str, product: str, quantity: int, location_label: str) -> list[Offer]:
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_function(RESULTS_READY_JS, timeout=PAGE_TIMEOUT_MS)
    postal_code, locality = split_location(location_label)
    offers = []
    for card in page.evaluate(EXTRACT_CARDS_JS):
        price = parse_euro(card.get("perLiter"))
        vendor = (card.get("vendor") or "").strip()
        if not vendor or price is None:
            log.warning("Skipping unreadable offer card: %s", card)
            continue
        offers.append(Offer(
            vendor=vendor,
            product=product,
            quantity_l=quantity,
            postal_code=postal_code,
            locality=locality,
            price_per_l=price,
            total_price=parse_euro(card.get("total")),
            delivery_days=parse_days(card.get("delivery")),
        ))
    return offers


def scrape_all() -> list[Offer]:
    offers: list[Offer] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            for location in LOCATIONS:
                page = new_page(browser)
                try:
                    location_label, available = open_search(page, location)
                except Exception as exc:
                    log.error("Could not resolve location %r: %s", location, exc)
                    continue
                finally:
                    page.context.close()
                products = [p for p in available if not PRODUCTS or p in PRODUCTS]
                log.info("%s: products %s", location_label, products)

                for product in products:
                    page = new_page(browser)
                    try:
                        location_label, base_url = offers_url_for(page, location, product)
                        for quantity in QUANTITIES:
                            url = with_quantity(base_url, quantity)
                            for attempt in (1, 2):
                                try:
                                    found = read_offers(page, url, product, quantity, location_label)
                                    log.info("%s | %s | %d L: %d offers",
                                             location_label, product, quantity, len(found))
                                    offers.extend(found)
                                    break
                                except Exception as exc:
                                    log.warning("Attempt %d failed for %s: %s", attempt, url, exc)
                            time.sleep(PAUSE_BETWEEN_PAGES_S)
                    except Exception as exc:
                        log.error("Could not open offers for %s / %s: %s", location_label, product, exc)
                    finally:
                        page.context.close()
        finally:
            browser.close()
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


def save(offers: list[Offer], scraped_at: datetime) -> None:
    with connect_db() as conn, conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO prices (scraped_at, vendor, product, quantity_l, postal_code, locality,
                                   price_per_l, total_price, delivery_days)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            [(scraped_at, o.vendor, o.product, o.quantity_l, o.postal_code, o.locality,
              o.price_per_l, o.total_price, o.delivery_days) for o in offers],
        )


# --------------------------------------------------------------------------- main loop

def run_once(dry_run: bool) -> None:
    scraped_at = datetime.now(timezone.utc).replace(microsecond=0)
    started = time.monotonic()
    offers = scrape_all()
    if dry_run:
        for o in offers:
            print(f"{scraped_at:%Y-%m-%d %H:%M}Z  {o.postal_code} {o.locality:<12} {o.product:<14} "
                  f"{o.quantity_l:>5} L  {o.price_per_l} €/L  {o.total_price} €  "
                  f"{o.delivery_days} d  {o.vendor}")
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
    log.info("Locations=%s quantities=%s products=%s interval=%dmin",
             LOCATIONS, QUANTITIES, PRODUCTS or "all", INTERVAL_MINUTES)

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
