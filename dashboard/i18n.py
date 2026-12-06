"""Interface texts in French and English.

Each key holds both languages side by side, so a missing translation is easy to spot
(and is caught at import time). Placeholders use str.format: {qty}, {place}…
"""

LANGS = ("fr", "en")
DEFAULT_LANG = "fr"
JS_LOCALE = {"fr": "fr-CH", "en": "en-GB"}

MONTHS = {
    "fr": ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."],
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
}

TEXTS = {
    # page & navigation
    "site_title":        {"fr": "Prix du mazout", "en": "Mazout prices"},
    "title_in":          {"fr": "Prix du mazout à", "en": "Mazout prices in"},
    "guide_link":        {"fr": "Guide d'utilisation", "en": "User guide"},
    "nav_prices":        {"fr": "Prix", "en": "Prices"},
    "navigation":        {"fr": "Navigation", "en": "Navigation"},
    "version":           {"fr": "Version", "en": "Version"},
    "back_to_prices":    {"fr": "Retour aux prix", "en": "Back to prices"},
    "language":          {"fr": "Langue", "en": "Language"},

    # location & "near me"
    "near_me":           {"fr": "Près de chez moi", "en": "Near me"},
    "near_ok":           {"fr": "est la localité suivie la plus proche de vous (environ {km} km).",
                          "en": "is the closest tracked location to you (about {km} km)."},
    "near_ok_close":     {"fr": "est la localité suivie la plus proche de vous (à moins de 1 km).",
                          "en": "is the closest tracked location to you (less than 1 km away)."},
    "near_err_unknown":  {"fr": "Ce numéro postal (NPA) suisse est inconnu.",
                          "en": "That doesn't look like a Swiss postcode (NPA)."},
    "near_err_none":     {"fr": "Aucune des localités suivies n'a de coordonnées connues.",
                          "en": "None of the tracked locations has known coordinates."},
    "your_npa":          {"fr": "Votre NPA", "en": "Your postcode (NPA)"},
    "npa_placeholder":   {"fr": "p. ex. 1003", "en": "e.g. 1003"},
    "find_closest":      {"fr": "Trouver la plus proche", "en": "Find closest"},

    # filters
    "product":           {"fr": "Produit", "en": "Product"},
    "all_products":      {"fr": "Tous les produits", "en": "All products"},
    "offers_sub_all":    {"fr": "pour {qty} L à {place}", "en": "for {qty} L in {place}"},
    "sources_label":     {"fr": "Sources :", "en": "Sources:"},
    "src_ok":            {"fr": "{n} offres", "en": "{n} offers"},
    "src_ok_one":        {"fr": "1 offre", "en": "1 offer"},
    "src_error":         {"fr": "échec", "en": "failed"},
    "src_none":          {"fr": "Le robot n'a encore signalé l'état d'aucun vendeur : il tourne probablement avec une ancienne version. Reconstruisez-le : docker compose up -d --build",
                          "en": "The scraper hasn't reported any vendor status yet: it is probably running an older version. Rebuild it: docker compose up -d --build"},
    "src_disabled":      {"fr": "désactivé (absent de SOURCES)", "en": "disabled (not in SOURCES)"},
    "src_error_notice":  {"fr": "Échec du dernier relevé pour {source} : {message}",
                          "en": "The last collection from {source} failed: {message}"},
    "quantity":          {"fr": "Quantité", "en": "Quantity"},
    "period":            {"fr": "Période", "en": "Period"},
    "apply":             {"fr": "Appliquer", "en": "Apply"},
    "range_24h":         {"fr": "24 heures", "en": "24 hours"},
    "range_7d":          {"fr": "7 jours", "en": "7 days"},
    "range_30d":         {"fr": "30 jours", "en": "30 days"},
    "range_90d":         {"fr": "90 jours", "en": "90 days"},
    "range_all":         {"fr": "Tout", "en": "All"},
    "period_24h":        {"fr": "dernières 24 heures", "en": "last 24 hours"},
    "period_7d":         {"fr": "7 derniers jours", "en": "last 7 days"},
    "period_30d":        {"fr": "30 derniers jours", "en": "last 30 days"},
    "period_90d":        {"fr": "90 derniers jours", "en": "last 90 days"},
    "period_all":        {"fr": "depuis le début", "en": "since the start"},

    # summary tiles
    "summary":           {"fr": "Résumé", "en": "Summary"},
    "cheapest_now":      {"fr": "Le moins cher actuellement", "en": "Cheapest now"},
    "offers":            {"fr": "Offres", "en": "Offers"},
    "offers_sub":        {"fr": "pour {qty} L de {product} à {place}", "en": "for {qty} L of {product} in {place}"},
    "last_measured":     {"fr": "Dernier relevé", "en": "Last measured"},

    # tables
    "latest_prices":     {"fr": "Derniers prix", "en": "Latest prices"},
    "vat_incl":          {"fr": "TVA et livraison comprises", "en": "VAT and delivery included"},
    "vendor":            {"fr": "Vendeur", "en": "Vendor"},
    "price_100l":        {"fr": "CHF / 100 L", "en": "CHF / 100 L"},
    "total_for":         {"fr": "Total pour {qty} L", "en": "Total for {qty} L"},
    "total":             {"fr": "Total", "en": "Total"},
    "delivery_by":       {"fr": "Livraison au plus tard", "en": "Delivery by"},
    "measured_at":       {"fr": "Relevé le", "en": "Measured at"},
    "no_offers":         {"fr": "Aucune offre lors du dernier relevé pour ce produit et cette quantité.",
                          "en": "No offers in the latest measurement for this product and quantity."},
    "all_measurements":  {"fr": "Tous les relevés", "en": "All measurements"},
    "rows_partial":      {"fr": "Les {shown} plus récents sur {total} relevés, {period}",
                          "en": "Latest {shown} of {total} rows, {period}"},
    "rows_all":          {"fr": "{total} relevés, {period}", "en": "{total} rows, {period}"},

    # chart
    "chart_title":       {"fr": "Évolution du prix aux 100 litres", "en": "Price per 100 litres over time"},
    "chart_aria":        {"fr": "Graphique du prix aux 100 litres de chaque vendeur dans le temps. Les mêmes données figurent dans les tableaux de cette page.",
                          "en": "Line chart of the price per 100 litres for each vendor over time. The same data is in the tables on this page."},
    "chart_fallback":    {"fr": "Le graphique n'a pas pu être chargé. Les tableaux de cette page contiennent les mêmes données.",
                          "en": "The chart library could not be loaded. The tables on this page hold the same data."},
    "no_measurements":   {"fr": "Aucun relevé sur cette période.", "en": "No measurements in this period."},

    # empty state & footer
    "empty_title":       {"fr": "Pas encore de données", "en": "No data yet"},
    "empty_text":        {"fr": "Les premiers prix apparaîtront ici après le prochain relevé, prévu le {next}.",
                          "en": "The first prices will appear here after the next collection, due {next}."},
    "footer_sources":    {"fr": "Prix tirés des sites publics des vendeurs (Migrol, Roy Mazout et Diesel, Agrola), TVA et livraison comprises.",
                          "en": "Prices from the vendors' public websites (Migrol, Roy Mazout et Diesel, Agrola), VAT and delivery included."},
    "schedule_window":   {"fr": "Relevés toutes les {every} de {start} à {end} (heure suisse){days}.",
                          "en": "Collected every {every} from {start} to {end} (Swiss time){days}."},
    "schedule_always":   {"fr": "Relevés toutes les {every}{days}.", "en": "Collected every {every}{days}."},
    "schedule_workdays": {"fr": ", du lundi au vendredi", "en": ", Monday to Friday"},
    "rests_night":       {"fr": "la nuit", "en": "at night"},
    "rests_weekend":     {"fr": "le week-end", "en": "at weekends"},
    "rests_nightweekend": {"fr": "la nuit et le week-end", "en": "at night and at weekends"},
    "every_hour":        {"fr": "heures", "en": "hour"},
    "every_n_min":       {"fr": "{n} minutes", "en": "{n} minutes"},
    "footer_last":       {"fr": "Dernières données reçues le {time} ({ago}).", "en": "Last data received {time} ({ago})."},
    "footer_stale":      {"fr": "Les derniers relevés prévus manquent : les prix ne sont peut-être plus à jour.",
                          "en": "The latest scheduled collections are missing: prices may be out of date."},
    "footer_coords":     {"fr": "Coordonnées des NPA :", "en": "Postcode coordinates:"},
    "db_unreachable":    {"fr": "Base de données injoignable", "en": "Database unreachable"},

    # relative times
    "ago_now":           {"fr": "à l'instant", "en": "just now"},
    "ago_min":           {"fr": "il y a {n} min", "en": "{n} min ago"},
    "ago_h":             {"fr": "il y a {n} h", "en": "{n} h ago"},
    "ago_d":             {"fr": "il y a {n} jours", "en": "{n} days ago"},

    # texts used by dashboard.js
    "js_locating":       {"fr": "Localisation…", "en": "Locating…"},
    "js_geo_insecure":   {"fr": "Votre navigateur ne partage votre position que sur une connexion sécurisée (HTTPS). Saisissez plutôt votre NPA :",
                          "en": "Your browser only shares your location over a secure connection (HTTPS). Enter your postcode (NPA) instead:"},
    "js_geo_denied":     {"fr": "L'accès à votre position a été refusé. Saisissez plutôt votre NPA :",
                          "en": "Location access was refused. Enter your postcode (NPA) instead:"},
    "js_geo_unavailable": {"fr": "Votre position n'est pas disponible pour le moment. Saisissez plutôt votre NPA :",
                           "en": "Your location isn't available right now. Enter your postcode (NPA) instead:"},
    "js_y_axis":         {"fr": "CHF aux 100 L", "en": "CHF per 100 L"},
}

JS_KEYS = [key for key in TEXTS if key.startswith("js_")]

_missing = [key for key, langs in TEXTS.items() if set(langs) != set(LANGS)]
if _missing:
    raise RuntimeError(f"Missing translations for: {_missing}")


def t(key: str, lang: str, **values) -> str:
    text = TEXTS[key].get(lang) or TEXTS[key][DEFAULT_LANG]
    return text.format(**values) if values else text
