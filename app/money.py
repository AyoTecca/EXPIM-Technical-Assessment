"""Exact money arithmetic. Amounts are integer kopecks everywhere inside the app."""

import re
from decimal import ROUND_HALF_UP, Decimal

MAX_UNIT_PRICE = 100_000_000 * 100  # kopecks
MAX_EXPENSE = 1_000_000_000 * 100  # kopecks
MAX_LEDGER_KOPECKS = 9_007_199_254_740_991  # JavaScript Number.MAX_SAFE_INTEGER

_AMOUNT = re.compile(r"-?\d{1,12}([.,]\d{1,12})?", re.ASCII)


def parse_rubles(value: str | int) -> int:
    """Convert a ruble amount ("800", "800.50", "800,5") to kopecks, exactly."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("Сумму нужно передавать строкой или целым числом")
    text = str(value).strip().replace(" ", "")
    if not _AMOUNT.fullmatch(text):
        raise ValueError("Некорректная сумма: ожидается число, например 1500 или 99,90")
    kopecks = Decimal(text.replace(",", ".")) * 100
    if kopecks != kopecks.to_integral_value():
        raise ValueError("Доли копейки не поддерживаются: не более двух знаков после запятой")
    return int(kopecks)


def margin_percent(profit: int, revenue: int) -> str | None:
    """Profit margin rounded for presentation; None when there is no revenue."""
    if revenue == 0:
        return None
    ratio = Decimal(profit) * 100 / Decimal(revenue)
    return str(ratio.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
