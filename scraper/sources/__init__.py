"""Price sources. Each module exposes NAME, NEEDS_BROWSER and
fetch(locations, quantities, browser) -> list[Offer].  To add a source: write a module, register it here."""

from . import agrola, migrol, roy

REGISTRY = {module.NAME: module for module in (migrol, roy, agrola)}
