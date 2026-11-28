"""Market-native currency formatting (en-US ``$12,450`` vs en-IN ``₹4,85,000`` / ``₹4.85 L``)."""

from __future__ import annotations

MARKETS: dict[str, dict[str, str]] = {
    "US": {"currency": "USD", "locale": "en-US", "symbol": "$", "label": "United States", "flag": "🇺🇸",
           "regulator": "CMS / ACA + NAIC AI Model Bulletin"},
    "IN": {"currency": "INR", "locale": "en-IN", "symbol": "₹", "label": "India", "flag": "🇮🇳",
           "regulator": "IRDAI Master Circular on Health Insurance (2024)"},
}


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


def format_money(amount: float, market: str, *, decimals: int = 0) -> str:
    neg = amount < 0
    value = abs(float(amount))
    s = f"{value:.{decimals}f}"
    int_part, _, frac = s.partition(".")
    if market == "IN":
        body = group_indian(int_part)
        sym = "₹"
    else:
        body = f"{int(int_part):,}"
        sym = "$"
    out = f"{sym}{body}" + (f".{frac}" if decimals else "")
    return f"-{out}" if neg else out


def format_compact_inr(amount: float) -> str:
    v = float(amount)
    if abs(v) >= 1e7:
        return f"₹{v / 1e7:.2f} Cr"
    if abs(v) >= 1e5:
        return f"₹{v / 1e5:.2f} L"
    return format_money(v, "IN")
