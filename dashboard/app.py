"""Small dashboard over the prices recorded by the scraper, and the sign-up pages of the email alerts
(alerts.py: the only part that writes to the database)."""

from __future__ import annotations

import csv
import hashlib
import logging
import math
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

import psycopg
from flask import Flask, g, redirect, render_template, request, url_for
from markupsafe import escape
from psycopg.rows import dict_row

from alerts import bp as alerts_bp
from i18n import DEFAULT_LANG, JS_KEYS, JS_LOCALE, LANGS, MONTHS, t as translate

try:
    from runwindow import RunWindow
except ImportError:  # running from a checkout: the module lives in ../shared
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))
    from runwindow import RunWindow

# Empty = use the standard PGHOST/PGPORT/PGDATABASE/PGUSER/PGPASSWORD variables (set by docker-compose).
DATABASE_URL = os.getenv("DATABASE_URL", "")
TZ = ZoneInfo(os.getenv("DISPLAY_TZ", "Europe/Zurich"))

RANGES = {  # value -> timedelta, or None for "all"; labels live in i18n.py (range_*, period_*)
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
    "90d": timedelta(days=90),
    "all": None,
}
DEFAULT_RANGE = "7d"
ALL_PRODUCTS = "all"
SOURCE_NAMES = {"migrol": "Migrol", "roy": "Roy Mazout et Diesel", "agrola": "Agrola"}
# Same schedule as the scraper (same environment variables): used to tell visitors when prices are
# collected, and to warn only when an expected run is really missing (not every night after END_TIME).
WINDOW = RunWindow(int(os.getenv("SCRAPE_INTERVAL_MINUTES", "60")), os.getenv("START_TIME", "00:00"),
                   os.getenv("END_TIME", "23:59"), os.getenv("DISPLAY_TZ", "Europe/Zurich"),
                   workdays_only=os.getenv("ONLY_INCLUDE_WORKDAYS", "false").lower() in ("1", "true", "yes"))
# COLLAPSE_DATA_GAPS: squeeze the nights (and weekends) without runs out of the chart's time axis, each
# down to one interval, so the runs sit evenly spaced and the lines carry straight on. A run missing
# inside the window (scraper down, vendor without offer) keeps its real width and still breaks the line.
COLLAPSE_DATA_GAPS = os.getenv("COLLAPSE_DATA_GAPS", "true").lower() in ("1", "true", "yes")
SERIES_SLOTS = 8          # categorical palette size; vendors past this are drawn in neutral grey
HISTORY_ROWS = 300

app = Flask(__name__)
# Static files are linked with a content hash (?v=…), so browsers and Cloudflare may keep them a year:
# a changed file gets a new URL and is fetched again at once.
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 365 * 24 * 3600
# Under gunicorn, log through its handlers and level (info by default), so app.logger.info shows up
# in "docker compose logs dashboard".
if (gunicorn_log := logging.getLogger("gunicorn.error")).handlers:
    app.logger.handlers = gunicorn_log.handlers
    app.logger.setLevel(gunicorn_log.level)
app.register_blueprint(alerts_bp)


# --------------------------------------------------------------------------- build info (page footer)

def repo_web_url(remote: str) -> str | None:
    """git@github.com:User/Repo.git or https://[user:token@]github.com/User/Repo.git -> https://github.com/User/Repo.
    Any user name or token in the URL is dropped, never shown."""
    remote = remote.strip()
    if m := re.match(r"^[\w.-]+@([\w.-]+):(.+?)(?:\.git)?/?$", remote):
        return f"https://{m.group(1)}/{m.group(2)}"
    parts = urlsplit(remote)
    if parts.scheme in ("http", "https") and parts.hostname:
        return f"https://{parts.hostname}{re.sub(r'(\.git)?/?$', '', parts.path)}"
    return None


def load_build_info() -> dict:
    """Version and last commit, written at image build time (see dashboard/Dockerfile).
    From a plain checkout (development), ask git directly."""
    here = Path(__file__).resolve().parent
    info_file = here / "build-info.txt"
    if info_file.exists():
        lines = info_file.read_text(encoding="utf-8").splitlines()
    else:
        root = here.parent
        version_file = root / "VERSION"
        lines = [version_file.read_text().strip() if version_file.exists() else ""]
        try:
            log = subprocess.run(["git", "-C", str(root), "log", "-1", "--format=%h%n%s%n%cI"],
                                 capture_output=True, text=True, timeout=5)
            remote = subprocess.run(["git", "-C", str(root), "remote", "get-url", "origin"],
                                    capture_output=True, text=True, timeout=5)
            if log.returncode == 0:
                lines += log.stdout.splitlines()[:3] + [remote.stdout.strip()]
        except (OSError, subprocess.SubprocessError):
            pass
    version, commit, subject, date_iso, remote = (lines + [""] * 5)[:5]
    repo_url = os.getenv("REPO_URL") or repo_web_url(remote)
    owner_url = repo_url.rsplit("/", 1)[0] if repo_url and repo_url.count("/") >= 4 else None
    try:
        committed = datetime.fromisoformat(date_iso.strip()) if date_iso.strip() else None
    except ValueError:
        committed = None
    return {
        "version": version.strip() or None,
        "commit": commit.strip() or None,
        "subject": subject.strip() or None,
        "date": committed,
        "repo_url": repo_url,
        "owner_url": os.getenv("GITHUB_URL") or owner_url,
        "owner": (os.getenv("GITHUB_URL") or owner_url or "").rstrip("/").rsplit("/", 1)[-1] or None,
    }


BUILD = load_build_info()
_asset_versions: dict[str, str] = {}


def asset(filename: str) -> str:
    """URL of a static file with a short hash of its content, e.g. /static/style.css?v=3f2a91c0."""
    if filename not in _asset_versions:
        path = Path(app.static_folder) / filename
        _asset_versions[filename] = hashlib.sha256(path.read_bytes()).hexdigest()[:8] if path.exists() else "0"
    return url_for("static", filename=filename, v=_asset_versions[filename])


# --------------------------------------------------------------------------- postal-code coordinates

def _postal_codes_file() -> Path:
    here = Path(__file__).resolve().parent
    for candidate in (here / "data" / "ch_postal_codes.csv", here.parent / "data" / "ch_postal_codes.csv"):
        if candidate.exists():
            return candidate
    raise FileNotFoundError("data/ch_postal_codes.csv not found")


def load_postal_codes() -> dict[str, list[tuple[str, float, float]]]:
    """Swiss postcodes (NPA) -> [(place, lat, lng)], from GeoNames (CC BY 4.0)."""
    table: dict[str, list[tuple[str, float, float]]] = {}
    with open(_postal_codes_file(), encoding="utf-8") as f:
        for row in csv.DictReader(f):
            table.setdefault(row["postal_code"], []).append(
                (row["place"], float(row["lat"]), float(row["lng"])))
    return table


POSTAL_CODES = load_postal_codes()


def coords_for(postal_code: str, place: str | None = None) -> tuple[float, float] | None:
    entries = POSTAL_CODES.get(postal_code)
    if not entries:
        return None
    if place:
        for name, lat, lng in entries:
            if name.casefold() == place.casefold():
                return lat, lng
    # Unknown place name: use the centre of all places sharing the postal code.
    return (sum(e[1] for e in entries) / len(entries), sum(e[2] for e in entries) / len(entries))


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lng1, lat2, lng2 = map(math.radians, (*a, *b))
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2)
    return 2 * 6371 * math.asin(math.sqrt(h))


def parse_near(value: str) -> tuple[float, float] | None:
    """'50.85,4.35' (browser position) or '4000' (a postal code typed by the user)."""
    value = value.strip()
    if m := re.fullmatch(r"(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)", value):
        return float(m.group(1)), float(m.group(2))
    if re.fullmatch(r"\d{4}", value):
        return coords_for(value)
    return None


# --------------------------------------------------------------------------- queries

def location_key(postal_code: str, locality: str) -> str:
    return f"{postal_code}|{locality}"


def fetch_locations(cur) -> list[dict]:
    cur.execute("""SELECT postal_code, locality, max(scraped_at) AS last_seen
                   FROM offers GROUP BY postal_code, locality ORDER BY postal_code, locality""")
    rows = cur.fetchall()
    for r in rows:
        r["key"] = location_key(r["postal_code"], r["locality"])
        r["label"] = f"{r['postal_code']} {r['locality']}".strip()
        r["coords"] = coords_for(r["postal_code"], r["locality"])
    return rows


def nearest_location(locations: list[dict], point: tuple[float, float]) -> tuple[dict, float] | None:
    candidates = [(loc, distance_km(point, loc["coords"])) for loc in locations if loc["coords"]]
    return min(candidates, key=lambda c: c[1]) if candidates else None


def pick(options: list, wanted, fallback=None):
    if wanted in options:
        return wanted
    if fallback in options:
        return fallback
    return options[0] if options else None


# --------------------------------------------------------------------------- language & formatting

def current_lang() -> str:
    return g.get("lang", DEFAULT_LANG)


def _day(d) -> str:
    """'3 déc. 2026' / '3 Dec 2026' (month names don't depend on the server's locale)."""
    return f"{d.day} {MONTHS[current_lang()][d.month - 1]} {d.year}"


def fmt_time(dt: datetime | None, style: str = "full") -> str:
    if dt is None:
        return "—"
    local = dt.astimezone(TZ)
    if style == "time":
        return local.strftime("%H:%M")
    if style == "date":
        return _day(local)
    return f"{_day(local)}, {local:%H:%M}"


def fmt_chf(value) -> str:
    """Swiss style: 4'092.90"""
    return "—" if value is None else f"{value:,.2f}".replace(",", "'")


def fmt_date(value) -> str:
    return "—" if value is None else _day(value)


def fmt_ago(dt: datetime | None) -> str:
    if dt is None:
        return ""
    minutes = int((datetime.now(timezone.utc) - dt).total_seconds() // 60)
    lang = current_lang()
    if minutes < 1:
        return translate("ago_now", lang)
    if minutes < 60:
        return translate("ago_min", lang, n=minutes)
    if minutes < 48 * 60:
        return translate("ago_h", lang, n=minutes // 60)
    return translate("ago_d", lang, n=minutes // 1440)


app.jinja_env.filters.update(time=fmt_time, ago=fmt_ago, chf=fmt_chf, date=fmt_date)


@app.before_request
def choose_language():
    """?lang= wins (and is remembered in a cookie), then the cookie, then the browser's languages."""
    wanted = request.args.get("lang")
    if wanted in LANGS:
        g.lang, g.remember_lang = wanted, True
    elif request.cookies.get("lang") in LANGS:
        g.lang = request.cookies["lang"]
    else:
        g.lang = request.accept_languages.best_match(LANGS) or DEFAULT_LANG


@app.after_request
def remember_language(response):
    if g.get("remember_lang"):
        response.set_cookie("lang", g.lang, max_age=365 * 24 * 3600, samesite="Lax")
    return response


@app.context_processor
def inject_i18n():
    lang = current_lang()

    def lang_url(code: str) -> str:
        args = {k: v for k, v in request.args.items() if k not in ("near", "near_km", "near_error")}
        args["lang"] = code
        return f"{request.path}?{urlencode(args)}"

    every = (translate("every_hour", lang) if WINDOW.interval == timedelta(hours=1)
             else translate("every_n_min", lang, n=int(WINDOW.interval.total_seconds() // 60)))
    days = translate("schedule_workdays", lang) if WINDOW.workdays_only else ""
    schedule = {"every": every, "start": f"{WINDOW.start:%H:%M}", "end": f"{WINDOW.end:%H:%M}", "always": WINDOW.always}
    schedule["text"] = (translate("schedule_always", lang, every=every, days=days) if WINDOW.always
                        else translate("schedule_window", lang, days=days, **schedule))
    # When the scraper rests ("at night", "at weekends"…), for the guide; None if it never does.
    rests = ("night" if not WINDOW.always else "") + ("weekend" if WINDOW.workdays_only else "")
    schedule["rests"] = translate(f"rests_{rests}", lang) if rests else None
    return {
        "build": BUILD,
        "schedule": schedule,
        "collapse_gaps": COLLAPSE_DATA_GAPS,
        "asset": asset,
        "lang": lang,
        "langs": LANGS,
        "t": lambda key, **values: translate(key, lang, **values),
        "lang_url": lang_url,
        "js_texts": {"locale": JS_LOCALE[lang], **{k: translate(k, lang) for k in JS_KEYS}},
    }


# --------------------------------------------------------------------------- routes

@app.errorhandler(psycopg.OperationalError)
def database_unreachable(exc):
    """Say why, instead of a bare 500 (wrong password, database not started…)."""
    app.logger.error("Database unreachable: %s", exc)
    return (f"<h1>{escape(translate('db_unreachable', current_lang()))}</h1><pre>{escape(str(exc).strip())}</pre>"
            "<p>Check <code>docker compose logs db</code> and the POSTGRES_* values in <code>.env</code>.</p>", 503)


@app.get("/healthz")
def healthz():
    try:
        with psycopg.connect(DATABASE_URL, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
    except psycopg.OperationalError as exc:
        return {"ok": False, "error": str(exc).strip()}, 503
    return {"ok": True}


def is_stale(last_any: datetime | None) -> bool:
    """True when the last two runs that should have finished by now (15 min grace) are both missing.
    One missed run is tolerated; the night outside START_TIME–END_TIME never counts as missing."""
    if last_any is None:
        return False
    expected = WINDOW.latest_before(datetime.now(timezone.utc) - timedelta(minutes=15), count=2)
    return len(expected) == 2 and last_any < expected[1] - timedelta(minutes=1)


def fetch_source_status(conn, cur) -> list[dict]:
    """Latest run status of each source (ok / error / disabled), oldest databases may not have the table yet."""
    try:
        with conn.transaction():           # savepoint: a missing table must not break the page's other queries
            cur.execute("""SELECT DISTINCT ON (source) source, scraped_at, status, offers, message
                           FROM source_runs ORDER BY source, scraped_at DESC""")
            rows = cur.fetchall()
    except psycopg.errors.UndefinedTable:
        return []
    order = list(SOURCE_NAMES)
    for row in rows:
        row["name"] = SOURCE_NAMES.get(row["source"], row["source"])
    return sorted(rows, key=lambda r: order.index(r["source"]) if r["source"] in order else len(order))


def epoch_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def chart_points(rows: list[tuple[datetime, float]]) -> list[list]:
    """One line's [ms, price] points, with a [ms, None] break where the vendor had no price for a while
    (more than 2.5 × its usual spacing), so the line isn't drawn straight across a missing stretch.
    With COLLAPSE_DATA_GAPS, only the time inside the collection window counts: the nights and weekends
    when the scraper rests never break the line, an outage during the day still does."""
    def spacing(a: datetime, b: datetime) -> float:
        return (WINDOW.active_between(a, b) if COLLAPSE_DATA_GAPS else b - a).total_seconds()

    gaps = [spacing(a, b) for (a, _), (b, _) in zip(rows, rows[1:])]
    usual = sorted(gaps)[len(gaps) // 2] if gaps else 0
    points = []
    for i, (at, price) in enumerate(rows):
        if i and usual and gaps[i - 1] > 2.5 * usual:
            points.append([epoch_ms(rows[i - 1][0] + (at - rows[i - 1][0]) / 2), None])
        points.append([epoch_ms(at), price])
    return points


def render_empty():
    next_run = WINDOW.next_after(datetime.now(timezone.utc))
    return render_template("index.html", empty=True, locations=[], ranges=RANGES, next_run=next_run)


@app.get("/guide")
def guide():
    return render_template("guide.html")


@app.get("/")
def index():
    args = request.args
    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn, conn.cursor() as cur:
        try:
            locations = fetch_locations(cur)
        except psycopg.errors.UndefinedTable:      # the scraper creates the table on its first start
            return render_empty()

        # "Near me": resolve to the closest scraped location, then redirect to a clean URL
        # (so the visitor's position doesn't stay in the address bar or the filter form).
        if near := args.get("near", "").strip():
            point = parse_near(near)
            params = {k: v for k, v in args.items() if k in ("product", "quantity", "range")}
            if point is None:
                params["near_error"] = "unknown"
            elif (found := nearest_location(locations, point)) is None:
                params["near_error"] = "none"
            else:
                loc, km = found
                params.update(location=loc["key"], near_km=f"{km:.0f}")
            return redirect("/?" + urlencode(params))

        if not locations:
            return render_empty()

        by_key = {loc["key"]: loc for loc in locations}
        latest_loc = max(locations, key=lambda l: l["last_seen"])
        location = by_key.get(args.get("location"), latest_loc)
        pc, loc_name = location["postal_code"], location["locality"]

        cur.execute("SELECT DISTINCT product FROM offers WHERE postal_code=%s AND locality=%s ORDER BY 1",
                    (pc, loc_name))
        products = [r["product"] for r in cur.fetchall()]
        # Default: every product at once, so all vendors appear; a grade can still be picked.
        product = args.get("product") if args.get("product") in products else ALL_PRODUCTS
        if product == ALL_PRODUCTS:
            product_sql, product_params = "", ()
        else:
            product_sql, product_params = " AND product=%s", (product,)

        cur.execute(f"""SELECT DISTINCT quantity_l FROM offers
                        WHERE postal_code=%s AND locality=%s{product_sql} ORDER BY 1""",
                    (pc, loc_name) + product_params)
        quantities = [r["quantity_l"] for r in cur.fetchall()]
        quantity = pick(quantities, args.get("quantity", type=int), fallback=3000)

        range_key = args.get("range") if args.get("range") in RANGES else DEFAULT_RANGE
        delta = RANGES[range_key]
        since = datetime.now(timezone.utc) - delta if delta else None

        where = f"postal_code=%s AND locality=%s{product_sql} AND quantity_l=%s"
        filt = (pc, loc_name) + product_params + (quantity,)

        cur.execute(f"""SELECT vendor, source, product, product_name, price_chf_100l, total_chf, delivery_by, scraped_at
                        FROM offers
                        WHERE {where} AND scraped_at = (SELECT max(scraped_at) FROM offers WHERE {where})
                        ORDER BY price_chf_100l, vendor, product""", filt + filt)
        latest = cur.fetchall()

        cur.execute(f"""SELECT scraped_at, vendor, product, product_name, price_chf_100l, total_chf, delivery_by
                        FROM offers
                        WHERE {where} AND (%s::timestamptz IS NULL OR scraped_at >= %s)
                        ORDER BY scraped_at""", filt + (since, since))
        history = cur.fetchall()

        # Colour follows the vendor, not its rank: slot = order of first appearance at this location.
        cur.execute("""SELECT vendor FROM offers WHERE postal_code=%s AND locality=%s
                       GROUP BY vendor ORDER BY min(scraped_at), vendor""", (pc, loc_name))
        slots = {r["vendor"]: i for i, r in enumerate(cur.fetchall())}

        cur.execute("SELECT max(scraped_at) AS t FROM offers")
        last_any = cur.fetchone()["t"]

        sources = fetch_source_status(conn, cur)

    # One line per vendor (per vendor and grade when showing all products: Premium is dashed,
    # the colour stays the vendor's).
    series: dict[tuple, list] = {}
    for row in history:
        key = (row["vendor"], row["product"] if product == ALL_PRODUCTS else None)
        series.setdefault(key, []).append((row["scraped_at"], float(row["price_chf_100l"])))
    now = datetime.now(timezone.utc)
    # The scraper's rests over the chart's time span, for the browser to squeeze out of the time axis.
    rests = WINDOW.rests_between(since or history[0]["scraped_at"], now) if COLLAPSE_DATA_GAPS and history else []
    chart = {
        "series": [
            {"label": vendor if grade is None else f"{vendor} · {grade}",
             "slot": slots[vendor] if slots[vendor] < SERIES_SLOTS else None,
             "dashed": grade is not None and grade != "Eco",
             "points": chart_points(rows)}
            for (vendor, grade), rows in sorted(series.items(), key=lambda kv: (slots[kv[0][0]], kv[0][1] or ""))
        ],
        "since": epoch_ms(since) if since else None,
        "now": epoch_ms(now),
        "rests": [[epoch_ms(a), epoch_ms(b)] for a, b in rests],
        "interval": int(WINDOW.interval.total_seconds() * 1000),
        "tz": str(TZ),
    }

    return render_template(
        "index.html",
        empty=False,
        locations=locations, location=location,
        products=products, product=product, all_products=ALL_PRODUCTS,
        quantities=quantities, quantity=quantity,
        ranges=RANGES, range_key=range_key,
        latest=latest,
        history=list(reversed(history))[:HISTORY_ROWS], history_total=len(history),
        slots=slots, series_slots=SERIES_SLOTS,
        chart=chart,
        last_any=last_any,
        stale=is_stale(last_any),
        sources=sources,
        near_km=args.get("near_km"), near_error=args.get("near_error"),
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=True)
