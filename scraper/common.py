"""Shared pieces: settings, the Offer record, Swiss postcodes and text parsing."""

from __future__ import annotations

import csv
import math
import os
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path


# --------------------------------------------------------------------------- settings

def env_list(name: str, default: str) -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


PAGE_TIMEOUT_MS = int(os.getenv("PAGE_TIMEOUT_SECONDS", "45")) * 1000
PAUSE_BETWEEN_PAGES_S = float(os.getenv("PAUSE_BETWEEN_PAGES_SECONDS", "2"))
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) mazout-price-tracker"


# --------------------------------------------------------------------------- records

@dataclass(frozen=True)
class Location:
    postal_code: str          # Swiss NPA, e.g. "1003"
    locality: str             # e.g. "Lausanne"
    lat: float | None
    lng: float | None

    @property
    def label(self) -> str:
        return f"{self.postal_code} {self.locality}".strip()


@dataclass
class Offer:
    source: str               # module that produced it: "migrol", "roy", "agrola"
    vendor: str
    product: str              # normalised grade: "Eco", "Premium"
    quantity_l: int
    location: Location
    price_chf_100l: Decimal   # CHF per 100 litres, VAT and delivery included
    total_chf: Decimal | None
    delivery_by: date | None  # latest promised delivery date, if the vendor gives one
    product_name: str | None = None   # the vendor's own name, e.g. "AGROLA 130", "MIGROL ECO Plus"


# --------------------------------------------------------------------------- Swiss postcodes (GeoNames, CC BY 4.0)

def _postal_codes_file() -> Path:
    here = Path(__file__).resolve().parent
    for candidate in (here / "data" / "ch_postal_codes.csv", here.parent / "data" / "ch_postal_codes.csv"):
        if candidate.exists():
            return candidate
    raise FileNotFoundError("data/ch_postal_codes.csv not found")


def load_postal_codes() -> dict[str, list[tuple[str, float, float]]]:
    table: dict[str, list[tuple[str, float, float]]] = {}
    with open(_postal_codes_file(), encoding="utf-8") as f:
        for row in csv.DictReader(f):
            table.setdefault(row["postal_code"], []).append((row["place"], float(row["lat"]), float(row["lng"])))
    return table


POSTAL_CODES = load_postal_codes()


def resolve_location(entry: str) -> Location:
    """'1003' or '1003 Lausanne' -> Location with coordinates (None if the NPA is unknown)."""
    match = re.match(r"\s*(\d{4})\s*(.*)", entry)
    if not match:
        raise ValueError(f"LOCATIONS entry {entry!r} must start with a 4-digit Swiss postcode")
    postal_code, wanted = match.group(1), match.group(2).strip()
    places = POSTAL_CODES.get(postal_code, [])
    chosen = next((p for p in places if p[0].casefold() == wanted.casefold()), places[0] if places else None)
    if chosen is None:
        return Location(postal_code, wanted, None, None)
    return Location(postal_code, wanted or chosen[0], chosen[1], chosen[2])


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lng1, lat2, lng2 = map(math.radians, (*a, *b))
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2)
    return 2 * 6371 * math.asin(math.sqrt(h))


# --------------------------------------------------------------------------- parsing

def parse_chf(text: str | None) -> Decimal | None:
    """'CHF 4'092.90' -> 4092.90 ; 'CHF 136.43 par 100 litres' -> 136.43 ; '2.-' -> 2."""
    if not text:
        return None
    match = re.search(r"\d[\d'’   ]*(?:[.,]\d+)?", text)
    if not match:
        return None
    number = re.sub(r"['’   ]", "", match.group(0)).replace(",", ".")
    return Decimal(number)


def parse_swiss_date(text: str | None) -> date | None:
    """'23.12.2026' -> date(2026, 12, 23)."""
    match = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text or "")
    return date(int(match.group(3)), int(match.group(2)), int(match.group(1))) if match else None


def normalise_product(name: str) -> str:
    """Vendors name the same grades differently; map them to two grades so offers can be compared:
       Eco     = standard low-sulphur oil (Migrol ECO Plus, Roy Eco-Plus, AGROLA 130)
       Premium = practically sulphur-free (Migrol GREENLIFE, Roy Greenlife, AGROLA 160)"""
    clean = re.sub(r"[®™]", "", name).strip()
    lowered = clean.casefold()
    if "greenlife" in lowered or "premium" in lowered or re.search(r"\b160\b", lowered):
        return "Premium"
    if re.search(r"eco|öko|oeko|\b130\b", lowered):
        return "Eco"
    return re.sub(r"^(migrol|mazout|agrola)\s+", "", clean, flags=re.I)


def clean_product_name(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[®™]", "", name)).strip()


def run_pages(source: str, locations: list, quantities: list[int], read_page) -> list:
    """Call read_page(location, quantity) for every combination: 2 attempts each, a pause between pages.
    Raises if every page failed, so the source is reported as failed rather than "0 offers"."""
    import logging
    import time as _time

    log = logging.getLogger(source)
    offers, succeeded, last_error = [], 0, None
    for location in locations:
        for quantity in quantities:
            for attempt in (1, 2):
                try:
                    found = read_page(location, quantity)
                    log.info("%s | %s | %d L: %d offers", source, location.label, quantity, len(found))
                    offers.extend(found)
                    succeeded += 1
                    break
                except Exception as exc:
                    last_error = exc
                    log.warning("%s | %s | %d L: attempt %d failed: %s", source, location.label, quantity, attempt, exc)
            _time.sleep(PAUSE_BETWEEN_PAGES_S)
    if locations and quantities and not succeeded:
        raise RuntimeError(f"every page failed; last error: {str(last_error).splitlines()[0][:200]}")
    return offers


def html_to_text(html: str) -> str:
    html = re.sub(r"<!--.*?-->", " ", html, flags=re.S)            # commented-out old prices
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", html)
    text = text.replace("&nbsp;", " ").replace("&#39;", "'").replace("&rsquo;", "’").replace("&amp;", "&")
    return re.sub(r"\s+", " ", text)
