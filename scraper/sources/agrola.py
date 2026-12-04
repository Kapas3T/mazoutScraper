"""AGROLA (fenaco / LANDI): national network. Its public price calculator gives the price of the
nearest AGROLA outlet for a postcode and a quantity.

The calculator is the page embedded in agrola.ch/fr/particuliers/commander-mazout. It has no
result URL, so we fill in its form: postcode → (locality, when the postcode has several) →
quantity → "Calculer le prix". Offers have no stable CSS classes: each one is the block around
an <img alt="Product image">, read as text ("AGROLA 130 … CHF 132.90 par 100 litres avec 3000 litres").
Minimum 500 L; an unknown postcode gets a "contact us by phone" message instead of offers.
"""

from __future__ import annotations

import logging
import re
from decimal import Decimal

from playwright.sync_api import Browser

from common import PAGE_TIMEOUT_MS, Location, Offer, clean_product_name, normalise_product, parse_chf, run_pages

NAME = "agrola"
VENDOR = "Agrola"
URL = "https://fenaco-prod-websvc-agropolis-modcustomer-cdne.azureedge.net/fr/heizol"
NEEDS_BROWSER = True

log = logging.getLogger(__name__)

# Offers shown, or one of the messages that replace them.
DONE_JS = r"""
() => /par 100 litres|n.est pas atteinte|est requis|contacter par t[ée]l[ée]phone/i.test(document.body.innerText)
"""

OFFERS_JS = r"""
() => ({
    supplier: (document.querySelector('pre')?.innerText || '').split('\n')[0].trim(),
    offers: [...document.querySelectorAll('img[alt="Product image"]')].map(img =>
        (img.closest('.border') || img.parentElement.parentElement).innerText.replace(/\s+/g, ' ')),
})
"""


def read_page(browser: Browser, location: Location, quantity: int) -> list[Offer]:
    context = browser.new_context(locale="fr-CH", viewport={"width": 1280, "height": 900})
    context.set_default_timeout(PAGE_TIMEOUT_MS)
    try:
        page = context.new_page()
        page.goto(URL, wait_until="domcontentloaded")
        page.wait_for_selector("#postalCodeNpaId")

        # Type the postcode, then give the form time to look it up: it re-renders and would
        # otherwise wipe a quantity typed too early.
        page.click("#postalCodeNpaId")
        page.keyboard.type(location.postal_code, delay=50)
        page.wait_for_timeout(1500)

        # Postcodes with several localities (1950 Sion / Sion 4) ask which one.
        for select in page.locator("select:not(#unloadingPlacesId)").all():
            if select.is_visible():
                options = [o.strip() for o in select.locator("option").all_inner_texts()]
                wanted = next((i for i, o in enumerate(options) if o.casefold() == location.locality.casefold()), 1)
                select.select_option(index=min(wanted, len(options) - 1))

        page.click("#quantityId")
        page.keyboard.press("Control+A")
        page.keyboard.type(str(quantity), delay=30)
        page.locator("button:has-text('Calculer le prix')").click()
        page.wait_for_function(DONE_JS, timeout=PAGE_TIMEOUT_MS)
        if "par 100 litres" not in page.inner_text("body"):
            log.info("agrola | %s | %d L: no price offered (quantity limit or postcode not served)",
                     location.label, quantity)
            return []
        data = page.evaluate(OFFERS_JS)
    finally:
        context.close()

    offers = []
    for text in data["offers"]:
        name = re.match(r"\s*(AGROLA\s+\d+)", text)
        price = parse_chf(re.search(r"CHF\s*[\d'’.]+", text).group(0)) if re.search(r"CHF\s*\d", text) else None
        if not name or price is None:
            log.warning("agrola: unreadable offer: %s", text[:120])
            continue
        offers.append(Offer(
            source=NAME,
            vendor=VENDOR,
            product=normalise_product(name.group(1)),
            quantity_l=quantity,
            location=location,
            price_chf_100l=price,
            total_chf=(price * quantity / 100).quantize(Decimal("0.01")),
            delivery_by=None,
            product_name=clean_product_name(name.group(1)),
        ))
    if offers and data.get("supplier"):
        log.info("agrola | %s: delivered by %s", location.label, data["supplier"])
    return offers


def fetch(locations: list[Location], quantities: list[int], browser: Browser | None) -> list[Offer]:
    return run_pages(NAME, locations, quantities, lambda location, quantity: read_page(browser, location, quantity))
