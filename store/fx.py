"""Exchange rates: price of 1 DOGE in a fiat currency.

Sources: 'manual' (admin-entered, the default) and 'coingecko' (optional; review
their API terms before enabling in production). Every rate keeps its source and
timestamp, and checkout shows both. Stale rates are refused rather than guessed.
"""
from decimal import Decimal

import requests
from flask import current_app

from . import settings
from .db import execute, now, query

SUPPORTED = ("CAD", "USD")


def latest(currency, max_age_minutes=None):
    if currency not in SUPPORTED:
        return None
    row = query("SELECT * FROM fx_rates WHERE currency=? ORDER BY fetched_at DESC, id DESC LIMIT 1", (currency,), one=True)
    if row is None:
        return None
    max_age = settings.get("fx_max_age_minutes") if max_age_minutes is None else max_age_minutes
    if max_age and now() - row["fetched_at"] > max_age * 60:
        return None
    return row


def record(currency, rate_decimal_text, source):
    if currency not in SUPPORTED:
        raise ValueError("unsupported currency")
    d = Decimal(str(rate_decimal_text))
    if d <= 0:
        raise ValueError("rate must be positive")
    micro = int(d * 1_000_000)
    execute("INSERT INTO fx_rates(currency, rate_micro, source, fetched_at) VALUES (?,?,?,?)", (currency, micro, source, now()))
    return micro


def fetch_coingecko():
    url = "https://api.coingecko.com/api/v3/simple/price"
    r = requests.get(url, params={"ids": "dogecoin", "vs_currencies": ",".join(c.lower() for c in SUPPORTED)},
                     timeout=current_app.config["CHAIN_TIMEOUT"])
    r.raise_for_status()
    data = r.json().get("dogecoin") or {}
    got = {}
    for c in SUPPORTED:
        v = data.get(c.lower())
        if v:
            got[c] = record(c, str(v), "coingecko")
    return got
