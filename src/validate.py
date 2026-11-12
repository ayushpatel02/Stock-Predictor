"""Validation against Screener.in Excel exports.

Reads data/raw/<SYMBOL>/<SYMBOL>_screener.xlsx, finds the quarterly
section in the "Data Sheet" tab (or the first sheet that looks like one),
matches rows by period-end date, and writes
data/reports/validation_<SYMBOL>.csv plus an aggregate summary.

Screener layout — observed and confirmed when writing the parser:
  - The standard export puts raw quarterly, annual and balance-sheet
    sections on a sheet called "Data Sheet". Section headers appear in
    column A ("PROFIT & LOSS", "Quarters", "Balance Sheet").
  - Under the "Quarters" header, column A holds metric labels
    (Sales, Expenses, Operating Profit, Net Profit, EPS, …) and the row
    directly above those labels holds the quarter-end dates in columns
    B onwards (formatted as "Mar 2024" or Excel date cells).
  - Values are printed in Rs. Crore in the quarterly block (EPS in INR).
"""
from __future__ import annotations

import csv
import logging
import re
from datetime import date, datetime
from pathlib import Path
from typing import Iterable

import pandas as pd

from src.config import settings
from src.models import ValidationRow
from src.store import connect, fetch_figures

logger = logging.getLogger(__name__)


# Map our canonical figure names to the Screener label we expect to see.
SCREENER_LABELS: dict[str, str] = {
    "revenue_from_operations": "sales",
    "total_income": "sales",  # Screener's "Sales" is revenue; total_income falls back here
    "profit_before_tax": "profit before tax",
    "profit_after_tax": "net profit",
    "basic_eps": "eps",
    "diluted_eps": "eps",
}


QUARTERS_HEADER_RE = re.compile(r"^\s*quarters\b", re.IGNORECASE)
MONTH_END = {1: 31, 2: 29, 3: 31, 4: 30, 5: 31, 6: 30, 7: 31, 8: 31, 9: 30, 10: 31, 11: 30, 12: 31}


def quarter_to_end_date(quarter: str) -> date:
    """'Q2FY27' → 30 Sep 2026."""
    m = re.match(r"^Q([1-4])FY(\d{2})$", quarter.upper())
    if not m:
        raise ValueError(f"bad quarter string: {quarter!r}")
    qnum = int(m.group(1))
    fy = 2000 + int(m.group(2))
    # Q1 Apr-Jun → ends 30 Jun of (FY-1) calendar year; FY27 = Apr 2026 - Mar 2027
    month = [6, 9, 12, 3][qnum - 1]
    year = fy - 1 if qnum != 4 else fy
    day = MONTH_END[month]
    if month == 2 and not _is_leap(year):
        day = 28
    return date(year, month, day)


def _is_leap(y: int) -> bool:
    return (y % 4 == 0 and y % 100 != 0) or (y % 400 == 0)


def _parse_header_date(v) -> date | None:
    """Parse a quarterly-section header cell into a date."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str):
        s = v.strip()
        for fmt in ("%b %Y", "%B %Y", "%b-%y", "%b %Y.", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(s, fmt)
            except ValueError:
                continue
            # "Mar 2024" → 31 Mar 2024
            return _end_of_month(dt.date())
    return None


def _end_of_month(d: date) -> date:
    day = MONTH_END[d.month]
    if d.month == 2 and not _is_leap(d.year):
        day = 28
    return d.replace(day=day)


def _match_quarter_cols(
    row_dates: list[date | None], target: date
) -> int | None:
    """Return column index in row_dates whose date matches target within 10 days."""
    for i, d in enumerate(row_dates):
        if d is None:
            continue
        if abs((d - target).days) <= 10:
            return i
    return None


def _load_data_sheet(xlsx_path: Path) -> pd.DataFrame:
    """Return the Screener data sheet as a header-less DataFrame."""
    xls = pd.ExcelFile(xlsx_path)
    # Prefer the "Data Sheet" tab; fall back to first sheet
    sheet = "Data Sheet" if "Data Sheet" in xls.sheet_names else xls.sheet_names[0]
    df = pd.read_excel(xls, sheet_name=sheet, header=None, dtype=object)
    return df


def _find_quarters_block(df: pd.DataFrame) -> tuple[int, list[date | None]]:
    """Locate the 'Quarters' section header and return (header_row, dates).

    The row directly after the header holds the dates; the metric labels
    start on the following row.
    """
    col0 = df.iloc[:, 0].astype(str)
    hdr_idx = None
    for i, cell in enumerate(col0):
        if QUARTERS_HEADER_RE.match(cell):
            hdr_idx = i
            break
    if hdr_idx is None:
        raise ValueError("Could not find a 'Quarters' section in Screener export")
    date_row = df.iloc[hdr_idx + 1].tolist()
    dates = [_parse_header_date(v) for v in date_row]
    return hdr_idx + 2, dates  # first metric row, dates row


def _collect_quarterly_rows(df: pd.DataFrame, start_row: int) -> dict[str, list]:
    """From start_row until the block ends, map lowercased label -> values row."""
    out: dict[str, list] = {}
    for i in range(start_row, len(df)):
        label = df.iloc[i, 0]
        if label is None or (isinstance(label, float) and pd.isna(label)):
            break
        label_str = str(label).strip().lower()
        if not label_str:
            break
        out[label_str] = df.iloc[i].tolist()
    return out


def load_screener_quarter(xlsx_path: Path, quarter: str) -> dict[str, float | None]:
    """Return {canonical_name: value} for the given quarter, in INR crore (EPS in Rs)."""
    df = _load_data_sheet(xlsx_path)
    metric_start, dates = _find_quarters_block(df)
    target = quarter_to_end_date(quarter)
    col = _match_quarter_cols(dates, target)
    if col is None:
        logger.warning("Screener has no column for %s (end %s)", quarter, target)
        return {}

    rows = _collect_quarterly_rows(df, metric_start)
    out: dict[str, float | None] = {}
    for canonical, label in SCREENER_LABELS.items():
        row = rows.get(label.lower())
        if row is None:
            out[canonical] = None
            continue
        v = row[col] if col < len(row) else None
        try:
            out[canonical] = float(v) if v is not None and not pd.isna(v) else None
        except (TypeError, ValueError):
            out[canonical] = None
    return out


def compare(extracted: float | None, screener: float | None) -> tuple[float | None, str]:
    """Return (diff_pct, status)."""
    if extracted is None or screener is None:
        return None, "missing"
    if screener == 0:
        return None, "missing"
    diff = abs(extracted - screener) / abs(screener)
    return diff, ("match" if diff <= 0.01 else "mismatch")


def validate_symbol(symbol: str) -> list[ValidationRow]:
    """Run validation for one symbol; write its CSV report."""
    sym = symbol.upper()
    xlsx = settings.raw_dir / sym / f"{sym}_screener.xlsx"
    if not xlsx.exists():
        logger.warning("no Screener file for %s at %s", sym, xlsx)
        return []

    with connect() as con:
        figures = fetch_figures(con, symbol=sym)

    # Group extracted figures by quarter
    by_quarter: dict[str, dict[str, dict]] = {}
    for f in figures:
        by_quarter.setdefault(f["quarter"], {})[f["name"]] = f

    rows: list[ValidationRow] = []
    for quarter, figs in sorted(by_quarter.items()):
        try:
            screener_vals = load_screener_quarter(xlsx, quarter)
        except Exception as exc:  # noqa: BLE001
            logger.warning("could not read Screener for %s %s: %s", sym, quarter, exc)
            screener_vals = {}

        for canonical in SCREENER_LABELS:
            ext = figs.get(canonical)
            ext_val = ext["value"] if ext else None
            page = ext["page"] if ext else None
            scr_val = screener_vals.get(canonical)
            diff, status = compare(ext_val, scr_val)
            rows.append(
                ValidationRow(
                    symbol=sym,
                    quarter=quarter,
                    name=canonical,
                    extracted_value=ext_val,
                    screener_value=scr_val,
                    diff_pct=diff,
                    status=status,  # type: ignore[arg-type]
                    page=page,
                )
            )

    _write_csv(sym, rows)
    return rows


def _write_csv(symbol: str, rows: Iterable[ValidationRow]) -> Path:
    settings.reports_dir.mkdir(parents=True, exist_ok=True)
    path = settings.reports_dir / f"validation_{symbol}.csv"
    with path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            ["symbol", "quarter", "name", "extracted", "screener", "diff_pct", "status", "page"]
        )
        for r in rows:
            writer.writerow(
                [
                    r.symbol,
                    r.quarter,
                    r.name,
                    r.extracted_value,
                    r.screener_value,
                    f"{r.diff_pct:.4f}" if r.diff_pct is not None else "",
                    r.status,
                    r.page or "",
                ]
            )
    return path


def summarise_all(rows_by_symbol: dict[str, list[ValidationRow]]) -> dict:
    total = 0
    matches = 0
    mismatches: list[dict] = []
    for sym, rows in rows_by_symbol.items():
        for r in rows:
            if r.status == "missing":
                continue
            total += 1
            if r.status == "match":
                matches += 1
            else:
                mismatches.append(
                    {
                        "symbol": sym,
                        "quarter": r.quarter,
                        "name": r.name,
                        "extracted": r.extracted_value,
                        "screener": r.screener_value,
                        "page": r.page,
                    }
                )
    return {
        "total_compared": total,
        "match_pct": (matches / total * 100.0) if total else 0.0,
        "mismatches": mismatches,
    }


def validate_all(symbol: str | None = None) -> dict:
    """Validate every symbol with a Screener file; write per-symbol CSVs."""
    results: dict[str, list[ValidationRow]] = {}
    raw = settings.raw_dir
    if not raw.exists():
        return {"total_compared": 0, "match_pct": 0.0, "mismatches": []}

    syms: list[str] = []
    for d in sorted(raw.iterdir()):
        if d.is_dir() and (d / f"{d.name}_screener.xlsx").exists():
            syms.append(d.name)

    if symbol:
        syms = [s for s in syms if s == symbol.upper()]

    for sym in syms:
        results[sym] = validate_symbol(sym)

    return summarise_all(results)
