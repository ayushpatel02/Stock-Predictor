"""Pure financial ratio functions and QoQ/YoY growth from the figures table.

All functions return None when an input is missing or a denominator is zero.
None of them raise.
"""
from __future__ import annotations

import re
from typing import Iterable

from src.models import RatioRow
from src.store import connect, fetch_figures


def _safe_div(numer: float | None, denom: float | None) -> float | None:
    if numer is None or denom is None:
        return None
    if denom == 0:
        return None
    return numer / denom


def growth(current: float | None, previous: float | None) -> float | None:
    """(current - previous) / previous. None if previous is None or 0."""
    if current is None or previous is None:
        return None
    if previous == 0:
        return None
    return (current - previous) / previous


def operating_margin(op_profit: float | None, revenue: float | None) -> float | None:
    """op_profit / revenue."""
    return _safe_div(op_profit, revenue)


def roe(net_profit: float | None, equity: float | None) -> float | None:
    """net_profit / equity."""
    return _safe_div(net_profit, equity)


def roce(ebit: float | None, equity: float | None, debt: float | None) -> float | None:
    """ebit / (equity + debt)."""
    if ebit is None or equity is None or debt is None:
        return None
    denom = equity + debt
    if denom == 0:
        return None
    return ebit / denom


def debt_to_equity(debt: float | None, equity: float | None) -> float | None:
    """debt / equity."""
    return _safe_div(debt, equity)


def eps(net_profit: float | None, shares_outstanding: float | None) -> float | None:
    """net_profit / shares_outstanding."""
    return _safe_div(net_profit, shares_outstanding)


def pe(price: float | None, eps_value: float | None) -> float | None:
    """price / eps."""
    return _safe_div(price, eps_value)


# ---------- QoQ / YoY from DuckDB ----------

_QUARTER_RE = re.compile(r"^Q([1-4])FY(\d{2})$")


def _quarter_sort_key(q: str) -> tuple[int, int]:
    m = _QUARTER_RE.match(q)
    if not m:
        return (0, 0)
    return (int(m.group(2)), int(m.group(1)))


def _prev_quarter(q: str) -> str | None:
    m = _QUARTER_RE.match(q)
    if not m:
        return None
    qn, fy = int(m.group(1)), int(m.group(2))
    if qn == 1:
        return f"Q4FY{fy - 1:02d}"
    return f"Q{qn - 1}FY{fy:02d}"


def _year_ago_quarter(q: str) -> str | None:
    m = _QUARTER_RE.match(q)
    if not m:
        return None
    qn, fy = int(m.group(1)), int(m.group(2))
    return f"Q{qn}FY{fy - 1:02d}"


def compute_growth_rows(symbol: str | None = None) -> list[RatioRow]:
    """Build QoQ and YoY growth rows for revenue and PAT from the figures table."""
    with connect() as con:
        figs = fetch_figures(con, symbol=symbol)

    # index: (symbol, quarter) -> {name: value}
    by_key: dict[tuple[str, str], dict[str, float | None]] = {}
    for f in figs:
        by_key.setdefault((f["symbol"], f["quarter"]), {})[f["name"]] = f["value"]

    metrics = [
        ("revenue", "revenue_from_operations"),
        ("pat", "profit_after_tax"),
    ]

    rows: list[RatioRow] = []
    keys = sorted(by_key.keys(), key=lambda k: (k[0], _quarter_sort_key(k[1])))
    for sym, q in keys:
        cur = by_key[(sym, q)]
        prev_q = _prev_quarter(q)
        yoy_q = _year_ago_quarter(q)
        prev = by_key.get((sym, prev_q)) if prev_q else None
        yoy = by_key.get((sym, yoy_q)) if yoy_q else None
        for label, name in metrics:
            rows.append(
                RatioRow(
                    symbol=sym,
                    quarter=q,
                    metric=label,
                    qoq=growth(cur.get(name), prev.get(name) if prev else None),
                    yoy=growth(cur.get(name), yoy.get(name) if yoy else None),
                )
            )
    return rows
