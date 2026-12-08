"""Email price alerts: the sign-up form, and the pages behind the links in the emails.

No account, no password. Each address has a secret token, and the links built on it (manage,
unsubscribe) are the only way in. An alert made from the public form stays pending, and sends
nothing, until the link in its confirmation email is used (double opt-in): nobody can sign up
someone else's address. The confirmation and manage pages ask for a click on a button rather than
acting on the link itself, because mail scanners open every link of an email.

The emails are not sent from here: the mailer reads the tables (see shared/alertdb.py).
"""

from __future__ import annotations

import os
import re
import secrets
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

import psycopg
from flask import Blueprint, current_app, g, redirect, render_template, request, url_for
from psycopg.rows import dict_row

from i18n import DEFAULT_LANG, t as translate

try:
    import alertdb
except ImportError:  # running from a checkout: the module lives in ../shared
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))
    import alertdb

bp = Blueprint("alerts", __name__, url_prefix="/alerts")

DATABASE_URL = os.getenv("DATABASE_URL", "")
ANY_PRODUCT = "all"
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
DONE_MESSAGES = ("confirmed", "added", "saved", "deleted")


def tr(key: str, **values) -> str:
    return translate(key, g.get("lang", DEFAULT_LANG), **values)


# --------------------------------------------------------------------------- database

_schema_ready = False


@contextmanager
def db():
    """Connection with dict rows; creates the alert tables on first use in this process."""
    global _schema_ready
    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
        if not _schema_ready:
            alertdb.ensure_schema(conn)
            _schema_ready = True
        yield conn


def load_choices(conn) -> dict | None:
    """What can be watched (the locations, grades and quantities the scraper collects), and the
    current cheapest price of each combination, shown next to the threshold. None before the first run."""
    try:
        with conn.transaction():
            # Index-only walk of offers_filter_idx: the latest measurement of each combination.
            rows = conn.execute("""
                SELECT DISTINCT ON (postal_code, locality, product, quantity_l)
                       postal_code, locality, product, quantity_l, price_chf_100l AS price
                FROM offers
                ORDER BY postal_code, locality, product, quantity_l, scraped_at DESC, price_chf_100l""").fetchall()
    except psycopg.errors.UndefinedTable:
        return None
    if not rows:
        return None
    locations: dict[str, str] = {}
    prices: dict[str, float] = {}
    for r in rows:
        loc = f"{r['postal_code']}|{r['locality']}"
        locations[loc] = f"{r['postal_code']} {r['locality']}".strip()
        prices[f"{loc}|{r['product']}|{r['quantity_l']}"] = float(r["price"])
        any_key = f"{loc}|{ANY_PRODUCT}|{r['quantity_l']}"
        prices[any_key] = min(prices.get(any_key, float("inf")), float(r["price"]))
    return {
        "locations": [{"key": k, "label": v} for k, v in locations.items()],
        "products": sorted({r["product"] for r in rows}),
        "quantities": sorted({r["quantity_l"] for r in rows}),
        "prices": prices,
    }


def fetch_subscriber(conn, token: str, confirmed_only: bool = True) -> dict | None:
    """The address behind a manage/unsubscribe link. The manage page only opens for a confirmed address:
    its link is never shown before that."""
    if not token:
        return None
    row = conn.execute("SELECT * FROM alert_subscribers WHERE token = %s", (token,)).fetchone()
    return row if row and (row["confirmed_at"] or not confirmed_only) else None


def fetch_alerts(conn, subscriber_id: int) -> list[dict]:
    return conn.execute(f"""
        SELECT * FROM price_alerts
        WHERE subscriber_id = %s
          AND (confirmed_at IS NOT NULL OR created_at > now() - interval '{alertdb.PENDING_DAYS} days')
        ORDER BY created_at, id""", (subscriber_id,)).fetchall()


def count_alerts(conn, subscriber_id: int) -> tuple[int, int]:
    """(all alerts, pending alerts) of an address."""
    row = conn.execute("""
        SELECT count(*) AS total, count(*) FILTER (WHERE confirmed_at IS NULL) AS pending
        FROM price_alerts WHERE subscriber_id = %s""", (subscriber_id,)).fetchone()
    return row["total"], row["pending"]


# --------------------------------------------------------------------------- the form

def parse_number(text: str, low: float, high: float, places: str) -> Decimal | None:
    """'95.50', '95,50' or "1'000" -> Decimal rounded to places ('0.01'); None if not a number in [low, high]."""
    try:
        value = Decimal(text.strip().replace("'", "").replace(",", "."))
    except InvalidOperation:
        return None
    if not value.is_finite() or not low <= value <= high:
        return None
    return value.quantize(Decimal(places))


def fmt_number(value) -> str:
    """Decimal('3.0') -> '3', Decimal('2.5') -> '2.5' (for the form and the rule chips)."""
    return "" if value is None else f"{float(value):g}"


bp.add_app_template_filter(fmt_number, "number")


@dataclass
class AlertForm:
    """The fields of one alert, as typed (kept as text to show them back with the errors)."""
    location: str = ""
    product: str = ANY_PRODUCT
    quantity: str = ""
    threshold_on: bool = False
    threshold: str = ""
    drop_on: bool = False
    drop_pct: str = ""
    drop_days: str = "7"
    low_on: bool = False
    low_days: str = "30"
    errors: dict = field(default_factory=dict)

    @classmethod
    def from_request(cls, data) -> AlertForm:
        return cls(
            location=data.get("location", ""), product=data.get("product", ANY_PRODUCT),
            quantity=data.get("quantity", ""),
            threshold_on=bool(data.get("threshold_on")), threshold=data.get("threshold", "").strip(),
            drop_on=bool(data.get("drop_on")), drop_pct=data.get("drop_pct", "").strip(),
            drop_days=data.get("drop_days", "7"),
            low_on=bool(data.get("low_on")), low_days=data.get("low_days", "30"),
        )

    @classmethod
    def from_alert(cls, a: dict) -> AlertForm:
        return cls(
            location=f"{a['postal_code']}|{a['locality']}", product=a["product"] or ANY_PRODUCT,
            quantity=str(a["quantity_l"]),
            threshold_on=a["threshold_chf"] is not None, threshold=fmt_number(a["threshold_chf"]),
            drop_on=a["drop_pct"] is not None, drop_pct=fmt_number(a["drop_pct"]),
            drop_days=str(a["drop_days"] or 7),
            low_on=a["low_days"] is not None, low_days=str(a["low_days"] or 30),
        )

    @classmethod
    def for_new(cls, args, choices: dict) -> AlertForm:
        """Empty form, on the location, grade and quantity the visitor was looking at (link from the prices page)."""
        locations = [loc["key"] for loc in choices["locations"]]
        quantities = [str(q) for q in choices["quantities"]]
        product = args.get("product", ANY_PRODUCT)
        return cls(
            location=args.get("location") if args.get("location") in locations else locations[0],
            product=product if product in choices["products"] else ANY_PRODUCT,
            quantity=args.get("quantity") if args.get("quantity") in quantities
            else ("3000" if "3000" in quantities else quantities[0]),
        )

    def validate(self, choices: dict) -> dict | None:
        """The columns of price_alerts for these fields, or None with self.errors filled in."""
        e = self.errors
        values: dict = {"threshold_chf": None, "drop_pct": None, "drop_days": None, "low_days": None}
        known_locations = {loc["key"] for loc in choices["locations"]}
        if (self.location not in known_locations
                or (self.product != ANY_PRODUCT and self.product not in choices["products"])
                or not self.quantity.isdigit() or int(self.quantity) not in choices["quantities"]):
            e["target"] = tr("alert_err_target")
        else:
            values["postal_code"], values["locality"] = self.location.split("|", 1)
            values["product"] = None if self.product == ANY_PRODUCT else self.product
            values["quantity_l"] = int(self.quantity)

        if not (self.threshold_on or self.drop_on or self.low_on):
            e["rules"] = tr("alert_err_rules")
        if self.threshold_on:
            values["threshold_chf"] = parse_number(self.threshold, *alertdb.THRESHOLD_RANGE, "0.01")
            if values["threshold_chf"] is None:
                e["threshold"] = tr("alert_err_threshold", low=alertdb.THRESHOLD_RANGE[0], high=alertdb.THRESHOLD_RANGE[1])
        if self.drop_on:
            values["drop_pct"] = parse_number(self.drop_pct, *alertdb.DROP_PCT_RANGE, "0.1")
            values["drop_days"] = int(self.drop_days) if self.drop_days in map(str, alertdb.DROP_DAYS) else None
            if values["drop_pct"] is None:
                e["drop"] = tr("alert_err_drop", low=fmt_number(alertdb.DROP_PCT_RANGE[0]), high=alertdb.DROP_PCT_RANGE[1])
            elif values["drop_days"] is None:
                e["drop"] = tr("alert_err_period")
        if self.low_on:
            values["low_days"] = int(self.low_days) if self.low_days in map(str, alertdb.LOW_DAYS) else None
            if values["low_days"] is None:
                e["low"] = tr("alert_err_period")
        return None if e else values


INSERT_ALERT_SQL = """
    INSERT INTO price_alerts (subscriber_id, postal_code, locality, product, quantity_l,
                              threshold_chf, drop_pct, drop_days, low_days, confirm_token, confirmed_at)
    VALUES (%(subscriber_id)s, %(postal_code)s, %(locality)s, %(product)s, %(quantity_l)s,
            %(threshold_chf)s, %(drop_pct)s, %(drop_days)s, %(low_days)s, %(confirm_token)s,
            CASE WHEN %(confirmed)s THEN now() END)
    RETURNING id"""


def new_token() -> str:
    return secrets.token_urlsafe(32)


def page(template: str, status: int = 200, **context):
    return render_template(f"alerts/{template}", drop_days=alertdb.DROP_DAYS, low_days=alertdb.LOW_DAYS,
                           pending_days=alertdb.PENDING_DAYS, any_product=ANY_PRODUCT, **context), status


def invalid_link():
    return page("message.html", 404, title=tr("alert_invalid_title"),
                text=tr("alert_invalid_text", days=alertdb.PENDING_DAYS), new_link=True)


@bp.after_request
def private_pages(response):
    """The links carry a secret token: keep it out of caches, search engines, and the Referer header
    sent to other sites (GitHub link in the footer)."""
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex"
    return response


# --------------------------------------------------------------------------- sign-up (public)

@bp.get("")
def new():
    with db() as conn:
        choices = load_choices(conn)
    if choices is None:
        return page("new.html", choices=None)
    return page("new.html", choices=choices, form=AlertForm.for_new(request.args, choices), email="")


@bp.post("")
def create():
    if request.form.get("website"):        # hidden field only bots fill in: pretend it worked
        return redirect(url_for(".sent", lang=g.lang))
    email = request.form.get("email", "").strip().lower()
    with db() as conn:
        choices = load_choices(conn)
        if choices is None:
            return redirect(url_for(".new", lang=g.lang))
        form = AlertForm.from_request(request.form)
        values = form.validate(choices)
        if len(email) > 254 or not EMAIL_RE.fullmatch(email):
            form.errors["email"] = tr("alert_err_email")
        if form.errors:
            return page("new.html", 400, choices=choices, form=form, email=email)

        alertdb.purge_expired(conn)
        # The same answer whether the address is new, known or over its limits: the form doesn't
        # tell who is signed up. The language only changes until the address is confirmed.
        subscriber = conn.execute("""
            INSERT INTO alert_subscribers (email, lang, token) VALUES (%s, %s, %s)
            ON CONFLICT (email) DO UPDATE
               SET lang = CASE WHEN alert_subscribers.confirmed_at IS NULL THEN EXCLUDED.lang
                               ELSE alert_subscribers.lang END
            RETURNING id""", (email, g.lang, new_token())).fetchone()
        total, pending = count_alerts(conn, subscriber["id"])
        if total >= alertdb.MAX_ALERTS or pending >= alertdb.MAX_PENDING:
            current_app.logger.warning("Alert sign-up ignored for subscriber #%d: %d alerts, %d pending",
                                       subscriber["id"], total, pending)
        else:
            token = new_token()
            alert = conn.execute(INSERT_ALERT_SQL, {**values, "subscriber_id": subscriber["id"],
                                                    "confirm_token": token, "confirmed": False}).fetchone()
            # Until the mailer sends the confirmation email, the link only goes to the log
            # (docker compose logs dashboard), to test the whole flow.
            current_app.logger.info("Alert #%d awaiting confirmation: %s",
                                    alert["id"], url_for(".confirm", token=token, _external=True))
    return redirect(url_for(".sent", lang=g.lang))


@bp.get("/sent")
def sent():
    return page("message.html", title=tr("alert_sent_title"),
                text=tr("alert_sent_text", days=alertdb.PENDING_DAYS), note=tr("alert_sent_spam"))


# --------------------------------------------------------------------------- confirmation link

def fetch_for_confirmation(conn, token: str) -> dict | None:
    if not token:
        return None
    return conn.execute(f"""
        SELECT a.*, s.email, s.token AS subscriber_token
        FROM price_alerts a JOIN alert_subscribers s ON s.id = a.subscriber_id
        WHERE a.confirm_token = %s
          AND (a.confirmed_at IS NOT NULL OR a.created_at > now() - interval '{alertdb.PENDING_DAYS} days')""",
                        (token,)).fetchone()


@bp.get("/confirm/<token>")
def confirm(token: str):
    with db() as conn:
        alert = fetch_for_confirmation(conn, token)
    if alert is None:
        return invalid_link()
    if alert["confirmed_at"]:              # link used again: straight to the manage page
        return redirect(url_for(".manage", token=alert["subscriber_token"], lang=g.lang))
    return page("confirm.html", alert=alert, token=token)


@bp.post("/confirm/<token>")
def confirm_post(token: str):
    with db() as conn:
        alert = fetch_for_confirmation(conn, token)
        if alert is None:
            return invalid_link()
        conn.execute("UPDATE price_alerts SET confirmed_at = now() WHERE id = %s AND confirmed_at IS NULL",
                     (alert["id"],))
        conn.execute("UPDATE alert_subscribers SET confirmed_at = coalesce(confirmed_at, now()) WHERE id = %s",
                     (alert["subscriber_id"],))
    return redirect(url_for(".manage", token=alert["subscriber_token"], lang=g.lang, done="confirmed"))


# --------------------------------------------------------------------------- manage link

def render_manage(conn, subscriber: dict, form: AlertForm | None = None, status: int = 200):
    choices = load_choices(conn)
    if choices and form is None:
        form = AlertForm.for_new({}, choices)
    done = request.args.get("done")
    return page("manage.html", status, subscriber=subscriber, alerts=fetch_alerts(conn, subscriber["id"]),
                choices=choices, form=form, done=done if done in DONE_MESSAGES else None)


@bp.get("/manage/<token>")
def manage(token: str):
    with db() as conn:
        subscriber = fetch_subscriber(conn, token)
        return render_manage(conn, subscriber) if subscriber else invalid_link()


@bp.post("/manage/<token>")
def add(token: str):
    """New alert from the manage page: the address is already proven, so it is active at once."""
    with db() as conn:
        subscriber = fetch_subscriber(conn, token)
        if subscriber is None:
            return invalid_link()
        choices = load_choices(conn)
        if choices is None:
            return redirect(url_for(".manage", token=token, lang=g.lang))
        form = AlertForm.from_request(request.form)
        values = form.validate(choices)
        if values and count_alerts(conn, subscriber["id"])[0] >= alertdb.MAX_ALERTS:
            form.errors["limit"] = tr("alert_err_limit", n=alertdb.MAX_ALERTS)
        if form.errors:
            return render_manage(conn, subscriber, form, 400)
        conn.execute(INSERT_ALERT_SQL, {**values, "subscriber_id": subscriber["id"],
                                        "confirm_token": new_token(), "confirmed": True})
        conn.execute("UPDATE alert_subscribers SET lang = %s WHERE id = %s", (g.lang, subscriber["id"]))
    return redirect(url_for(".manage", token=token, lang=g.lang, done="added"))


def fetch_own_alert(conn, subscriber: dict, alert_id: int) -> dict | None:
    return conn.execute("SELECT * FROM price_alerts WHERE id = %s AND subscriber_id = %s",
                        (alert_id, subscriber["id"])).fetchone()


@bp.route("/manage/<token>/<int:alert_id>", methods=["GET", "POST"])
def edit(token: str, alert_id: int):
    with db() as conn:
        subscriber = fetch_subscriber(conn, token)
        alert = subscriber and fetch_own_alert(conn, subscriber, alert_id)
        if not alert:
            return invalid_link()
        choices = load_choices(conn)
        if choices is None:
            return redirect(url_for(".manage", token=token, lang=g.lang))
        if request.method == "GET":
            return page("edit.html", subscriber=subscriber, alert=alert, choices=choices,
                        form=AlertForm.from_alert(alert))
        form = AlertForm.from_request(request.form)
        values = form.validate(choices)
        if values is None:
            return page("edit.html", 400, subscriber=subscriber, alert=alert, choices=choices, form=form)
        conn.execute("""
            UPDATE price_alerts
               SET postal_code = %(postal_code)s, locality = %(locality)s, product = %(product)s,
                   quantity_l = %(quantity_l)s, threshold_chf = %(threshold_chf)s, drop_pct = %(drop_pct)s,
                   drop_days = %(drop_days)s, low_days = %(low_days)s, updated_at = now()
             WHERE id = %(id)s""", {**values, "id": alert_id})
        conn.execute("UPDATE alert_subscribers SET lang = %s WHERE id = %s", (g.lang, subscriber["id"]))
    return redirect(url_for(".manage", token=token, lang=g.lang, done="saved"))


@bp.post("/manage/<token>/<int:alert_id>/delete")
def delete(token: str, alert_id: int):
    with db() as conn:
        subscriber = fetch_subscriber(conn, token)
        if subscriber is None:
            return invalid_link()
        conn.execute("DELETE FROM price_alerts WHERE id = %s AND subscriber_id = %s", (alert_id, subscriber["id"]))
    return redirect(url_for(".manage", token=token, lang=g.lang, done="deleted"))


# --------------------------------------------------------------------------- unsubscribe link

@bp.get("/unsubscribe/<token>")
def unsubscribe(token: str):
    with db() as conn:
        subscriber = fetch_subscriber(conn, token, confirmed_only=False)
    if subscriber is None:
        return invalid_link()
    return page("unsubscribe.html", subscriber=subscriber)


@bp.post("/unsubscribe/<token>")
def unsubscribe_post(token: str):
    """Also the target of the emails' one-click List-Unsubscribe header (RFC 8058), which POSTs without
    showing anything. Deletes the address and all its alerts. Idempotent: a second POST says the same."""
    with db() as conn:
        conn.execute("DELETE FROM alert_subscribers WHERE token = %s", (token,))
    return page("message.html", title=tr("alert_unsub_done_title"), text=tr("alert_unsub_done_text"))
