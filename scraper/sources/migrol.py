"""Migrol: national dealer. Its public order page computes a price per postcode and quantity.

Page: /fr/.../commander-mazout/?m=<litres>&zip=<NPA>  (built in the browser, so we use Chromium)
Each product is a `.shop__material` block with name, price per 100 L and total.
"""

from __future__ import annotations

import logging
import time

from playwright.sync_api import Browser
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from common import (PAGE_TIMEOUT_MS, PAUSE_BETWEEN_PAGES_S, Location, Offer,
                    normalise_product, parse_chf, parse_swiss_date)

NAME = "migrol"
VENDOR = "Migrol"
URL = ("https://www.migrol.ch/fr/chauffage-chaleur/acheter-combustibles/mazout/"
       "commander-mazout/?m={quantity}&zip={postal_code}#/")
NEEDS_BROWSER = True

log = logging.getLogger(__name__)

# While the price is being computed every block briefly shows "pas disponible", so first wait
# for a real number in at least one block…
PRICE_SHOWN_JS = """
() => [...document.querySelectorAll('.shop__material-price-per-unit')].some(e => /\\d/.test(e.innerText))
"""

# …then for every block to settle on a price or a genuine "not available".
READY_JS = """
() => {
    const blocks = [...document.querySelectorAll('.shop__material')];
    return blocks.length > 0 && blocks.every(b => {
        const loading = b.querySelector('.shop__material-price-loading');
        const busy = loading && getComputedStyle(loading).display !== 'none';
        const price = b.querySelector('.shop__material-price-per-unit')?.innerText || '';
        const unavailable = b.querySelector('.shop__material-price-unavailable')?.innerText || '';
        return !busy && (/\\d/.test(price) || unavailable.trim().length > 0);
    });
}
"""

EXTRACT_JS = """
() => ({
    products: [...document.querySelectorAll('.shop__material')].map(b => ({
        name:    b.querySelector('.shop__material-name')?.innerText,
        perUnit: b.querySelector('.shop__material-price-per-unit')?.innerText,
        total:   b.querySelector('.shop__material-price-total')?.innerText,
    })),
    // "La livraison s'effectuera à partir du 9.12.2026 jusqu'au 23.12.2026 …"
    deliveryTo: (document.body.innerText.match(/jusqu.au\\s+(\\d{1,2}\\.\\d{1,2}\\.\\d{4})/) || [])[1] || null,
})
"""


def read_page(browser: Browser, location: Location, quantity: int) -> list[Offer]:
    context = browser.new_context(locale="fr-CH", viewport={"width": 1280, "height": 900})
    context.set_default_timeout(PAGE_TIMEOUT_MS)
    try:
        page = context.new_page()
        page.goto(URL.format(quantity=quantity, postal_code=location.postal_code), wait_until="domcontentloaded")
        try:
            page.wait_for_function(PRICE_SHOWN_JS, timeout=PAGE_TIMEOUT_MS)
        except PlaywrightTimeout:
            data = page.evaluate(EXTRACT_JS)
            if data["products"] and not any(p.get("perUnit") for p in data["products"]):
                log.info("migrol | %s | %d L: no product available", location.label, quantity)
                return []
            raise
        page.wait_for_function(READY_JS, timeout=PAGE_TIMEOUT_MS)
        page.wait_for_timeout(500)
        data = page.evaluate(EXTRACT_JS)
    finally:
        context.close()

    offers = []
    for product in data["products"]:
        price = parse_chf(product.get("perUnit"))
        if price is None or not product.get("name"):
            continue                                   # "pas disponible dans la configuration souhaitée"
        offers.append(Offer(
            source=NAME,
            vendor=VENDOR,
            product=normalise_product(product["name"]),
            quantity_l=quantity,
            location=location,
            price_chf_100l=price,
            total_chf=parse_chf(product.get("total")),
            delivery_by=parse_swiss_date(data.get("deliveryTo")),
        ))
    return offers


def fetch(locations: list[Location], quantities: list[int], browser: Browser | None) -> list[Offer]:
    offers: list[Offer] = []
    for location in locations:
        for quantity in quantities:
            for attempt in (1, 2):
                try:
                    found = read_page(browser, location, quantity)
                    log.info("migrol | %s | %d L: %d offers", location.label, quantity, len(found))
                    offers.extend(found)
                    break
                except Exception as exc:
                    log.warning("migrol | %s | %d L: attempt %d failed: %s", location.label, quantity, attempt, exc)
            time.sleep(PAUSE_BETWEEN_PAGES_S)
    return offers
