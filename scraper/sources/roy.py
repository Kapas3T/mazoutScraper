"""Roy Mazout et Diesel (Villeret, Bernese Jura): one published price list for its delivery area.

The page is plain HTML: a price per 100 L for each product (valid for 2'500–5'000 L), a table of
surcharges for smaller orders, "prix sur demande" above a maximum, and a delivery radius.
We fetch it once per run and apply it to every configured postcode inside the radius.
"""

from __future__ import annotations

import logging
import os
import re
import urllib.request
from decimal import Decimal

from common import (USER_AGENT, Location, Offer, distance_km, html_to_text,
                    normalise_product, parse_chf, resolve_location)

PRODUCT_NAMES = {"Eco": "Mazout Eco-Plus", "Premium": "Mazout Greenlife"}

NAME = "roy"
VENDOR = "Roy Mazout et Diesel"
URL = "https://www.roy-mazout-diesel.ch/prix-mazout.php"
BASE = resolve_location("2613 Villeret")
DEFAULT_RADIUS_KM = 50
NEEDS_BROWSER = False
# The page says "Rayon : 50 km, sur demande si supérieur" (further on request). ROY_MAX_DISTANCE_KM
# overrides that limit for postcodes Roy does deliver to: 100 = up to 100 km, 0 = no limit.
MAX_DISTANCE_OVERRIDE = os.getenv("ROY_MAX_DISTANCE_KM", "").strip()

log = logging.getLogger(__name__)


def parse_price_list(text: str) -> dict:
    """Pull the products, surcharges, maximum quantity and radius out of the page text."""
    products: dict = {}
    for name, price in re.findall(r"Mazout\s+(Eco-Plus|Greenlife)\s+CHF\s*([\d'’.]+)\s*/\s*100\s*L", text, re.I):
        products.setdefault(normalise_product(name), parse_chf(price))   # first mention = current price
    surcharges = sorted((int(re.sub(r"\D", "", limit)), parse_chf(extra))
                        for limit, extra in re.findall(r"Moins de ([\d'’]+)\s*lts?\s*\+\s*CHF\s*([\d.]+)", text, re.I))
    above = re.search(r"Plus de ([\d'’]+)\s*lts?\s*:?\s*Prix sur demande", text, re.I)
    radius = re.search(r"Rayon\s*:?\s*(\d+)\s*km", text, re.I)
    return {
        "products": products,
        "surcharges": surcharges,                         # [(below_litres, chf_per_100l), ...] ascending
        "max_quantity": int(re.sub(r"\D", "", above.group(1))) if above else None,
        "radius_km": int(radius.group(1)) if radius else DEFAULT_RADIUS_KM,
    }


def surcharge_for(quantity: int, surcharges: list[tuple[int, Decimal]]) -> Decimal:
    """'Moins de 2'000 lts + CHF 5.-': the tightest bracket the quantity falls under applies."""
    for below, extra in surcharges:                       # ascending, so the first match is the tightest
        if quantity < below:
            return extra
    return Decimal("0")


def fetch(locations: list[Location], quantities: list[int], browser=None) -> list[Offer]:
    request = urllib.request.Request(URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        text = html_to_text(response.read().decode("utf-8", "replace"))
    prices = parse_price_list(text)
    if not prices["products"]:
        raise RuntimeError("no price found on the page (layout changed?)")

    max_km = float(prices["radius_km"])
    if MAX_DISTANCE_OVERRIDE:
        max_km = float(MAX_DISTANCE_OVERRIDE) or float("inf")

    offers: list[Offer] = []
    for location in locations:
        if location.lat is None or BASE.lat is None:
            continue
        km = distance_km((BASE.lat, BASE.lng), (location.lat, location.lng))
        if km > max_km:
            log.info("roy | %s: %.0f km from Villeret, beyond the %.0f km limit "
                     "(set ROY_MAX_DISTANCE_KM to include it)", location.label, km, max_km)
            continue
        for quantity in quantities:
            if prices["max_quantity"] and quantity > prices["max_quantity"]:
                continue                                   # "prix sur demande"
            extra = surcharge_for(quantity, prices["surcharges"])
            for product, base_price in prices["products"].items():
                price = base_price + extra
                offers.append(Offer(
                    source=NAME, vendor=VENDOR, product=product, quantity_l=quantity, location=location,
                    price_chf_100l=price,
                    total_chf=(price * quantity / 100).quantize(Decimal("0.01")),
                    delivery_by=None,
                    product_name=PRODUCT_NAMES.get(product, product),
                ))
        log.info("roy | %s: %d offers", location.label, sum(o.location == location for o in offers))
    return offers
