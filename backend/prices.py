"""Retain useful display precision for small spot prices."""
from math import floor, log10


def price_decimals(value: float) -> int:
    amount = abs(value)
    return max(4, min(16, 2 - floor(log10(amount)))) if 0 < amount < 1 else 2


def format_price(value: float) -> str:
    return f"{value:.{price_decimals(value)}f}"
