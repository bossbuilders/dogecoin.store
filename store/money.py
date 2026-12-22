"""Integer money helpers. No floats anywhere money is computed."""
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation

KOINU = 100_000_000
FIAT = {"CAD": ("$", "CAD"), "USD": ("US$", "USD")}


def parse_doge(text):
    """'12.5' -> 1250000000 koinu. Raises ValueError on bad input or >8 decimals."""
    try:
        d = Decimal(str(text).strip())
    except InvalidOperation:
        raise ValueError("not a number")
    if d < 0 or d.as_tuple().exponent < -8:
        raise ValueError("DOGE amounts allow up to 8 decimals")
    return int(d * KOINU)


def parse_fiat(text):
    """'19.99' -> 1999 cents."""
    try:
        d = Decimal(str(text).strip())
    except InvalidOperation:
        raise ValueError("not a number")
    if d < 0 or d.as_tuple().exponent < -2:
        raise ValueError("use at most 2 decimals")
    return int(d * 100)


def doge_str(koinu, places=None):
    """1250000000 -> '12.5'; trailing zeros trimmed unless places given."""
    sign = "-" if koinu < 0 else ""
    k = abs(int(koinu))
    whole, frac = divmod(k, KOINU)
    f = f"{frac:08d}"
    if places is None:
        f = f.rstrip("0")
    else:
        f = f[:places]
    return f"{sign}{whole:,}" + (f".{f}" if f else "")


def doge_exact(koinu):
    """Exact 8-decimal string for payment URIs, no thousands separators."""
    whole, frac = divmod(int(koinu), KOINU)
    return f"{whole}.{frac:08d}"


def fiat_str(cents, currency="CAD"):
    sym = FIAT.get(currency, ("", currency))[0]
    return f"{sym}{Decimal(int(cents)) / 100:,.2f}"


def fiat_to_koinu(cents, rate_micro):
    """Convert fiat cents to koinu using rate_micro = fiat units * 1e6 per DOGE. Rounds up (customer never underpays)."""
    if rate_micro <= 0:
        raise ValueError("bad rate")
    doge = (Decimal(int(cents)) / 100) / (Decimal(int(rate_micro)) / 1_000_000)
    return int((doge * KOINU).to_integral_value(rounding=ROUND_CEILING))


def koinu_to_fiat_cents(koinu, rate_micro):
    v = (Decimal(int(koinu)) / KOINU) * (Decimal(int(rate_micro)) / 1_000_000) * 100
    return int(v.to_integral_value(rounding=ROUND_HALF_UP))


def apply_bp(amount, bp):
    """amount * basis points / 10000, rounded half up. Basis points may carry a decimal (997.5 = 9.975%)."""
    return int((Decimal(int(amount)) * Decimal(str(bp)) / Decimal(10000)).to_integral_value(rounding=ROUND_HALF_UP))
