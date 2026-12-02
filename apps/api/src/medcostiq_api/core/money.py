"""Market-native currency formatting (en-US ``$12,450`` vs en-IN ``₹4,85,000`` / ``₹4.85 L``).

All server-side money rounding goes through :func:`round_half_up`: ``Decimal`` + ``ROUND_HALF_UP`` applied to the
shortest decimal representation of the float (``repr``). That is the rule the browser uses too (``Intl.NumberFormat``
rounds the shortest representation half-away-from-zero; ``apps/web/src/lib/format.ts`` ``roundHalfUp`` does the same
for the compact units), so a PDF, a copilot answer, an export and the UI print the same digits for the same number.
``tests/test_review_maths.py`` checks this against the web formatter on 200 shared vectors.
"""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Any

MARKETS: dict[str, dict[str, str]] = {
    "US": {"currency": "USD", "locale": "en-US", "symbol": "$", "label": "United States", "flag": "🇺🇸",
           "regulator": "CMS / ACA + NAIC AI Model Bulletin"},
    "IN": {"currency": "INR", "locale": "en-IN", "symbol": "₹", "label": "India", "flag": "🇮🇳",
           "regulator": "IRDAI Master Circular on Health Insurance (2024)"},
}
NOT_AVAILABLE = "—"  # what the web formatter shows for null / NaN / ±Infinity


def currency_for(market: str) -> str:
    return MARKETS[market]["currency"]


def group_indian(int_part: str) -> str:
    if len(int_part) <= 3:
        return int_part
    head, tail = int_part[:-3], int_part[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join([*groups, tail])


def is_finite_number(amount: Any) -> bool:
    try:
        return amount is not None and not isinstance(amount, bool) and math.isfinite(float(amount))
    except (TypeError, ValueError):
        return False


def round_half_up(amount: float | int | Decimal | str, decimals: int = 2) -> Decimal:
    """Round half away from zero on the shortest decimal form of ``amount``. Raises ``ValueError`` if not finite."""
    if isinstance(amount, Decimal):
        d = amount
    else:
        if not is_finite_number(amount):
            raise ValueError(f"Cannot round non-finite money amount {amount!r}")
        d = Decimal(repr(float(amount)))
    if not d.is_finite():
        raise ValueError(f"Cannot round non-finite money amount {amount!r}")
    with localcontext() as ctx:
        ctx.prec = 60
        return d.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)


def money_float(amount: Any, decimals: int = 2) -> float | None:
    """Money value for JSON / CSV exports: rounded to ``decimals`` (half up); ``None`` when not a finite number."""
    return float(round_half_up(amount, decimals)) if is_finite_number(amount) else None


def format_money(amount: Any, market: str, *, decimals: int = 0) -> str:
    if not is_finite_number(amount):
        return NOT_AVAILABLE
    value = float(amount)
    rounded = round_half_up(abs(value), decimals)
    neg = value < 0 or (value == 0 and math.copysign(1.0, value) < 0)
    int_part, _, frac = f"{rounded:.{decimals}f}".partition(".")
    if market == "IN":
        body = group_indian(int_part)
        sym = "₹"
    else:
        body = f"{int(int_part):,}"
        sym = "$"
    out = f"{sym}{body}" + (f".{frac}" if decimals else "")
    return f"-{out}" if neg else out


def _trim(d: Decimal) -> str:
    s = f"{d:.2f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def format_compact_inr(amount: Any) -> str:
    """``₹4.85 L`` / ``₹1.2 Cr`` (trailing zeros trimmed like the web); below one lakh the full ``₹45,000``.

    The unit is chosen after rounding, so ₹99,99,999.6 prints ``₹1 Cr`` rather than ``₹100 L``.
    """
    if not is_finite_number(amount):
        return NOT_AVAILABLE
    v = float(amount)
    sign = "-" if v < 0 else ""
    a = abs(v)
    if a < 1e5:
        return format_money(v, "IN")
    lakhs = round_half_up(a / 1e5, 2)
    if a >= 1e7 or lakhs >= 100:
        return f"{sign}₹{_trim(round_half_up(a / 1e7, 2))} Cr"
    return f"{sign}₹{_trim(lakhs)} L"
