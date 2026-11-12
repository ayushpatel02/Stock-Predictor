"""End-to-end test for the Screener validator using a synthetic xlsx."""
from __future__ import annotations

from datetime import date

from src.models import ExtractedFigure
from src.store import connect, upsert_figure
from src.validate import compare, quarter_to_end_date, validate_symbol


def test_quarter_to_end_date_q2fy27():
    assert quarter_to_end_date("Q2FY27") == date(2026, 9, 30)


def test_quarter_to_end_date_q4fy27():
    assert quarter_to_end_date("Q4FY27") == date(2027, 3, 31)


def test_compare_match_within_1pct():
    diff, status = compare(100.5, 100.0)
    assert status == "match"
    assert diff is not None


def test_compare_mismatch_over_1pct():
    diff, status = compare(110.0, 100.0)
    assert status == "mismatch"


def test_compare_missing_when_either_none():
    assert compare(None, 100)[1] == "missing"
    assert compare(100, None)[1] == "missing"
    assert compare(100, 0)[1] == "missing"


def test_validate_symbol_end_to_end(_isolated_data_dir, make_screener_xlsx):
    from src.config import settings

    sym = "INFY"
    quarter = "Q2FY27"
    quarter_end = date(2026, 9, 30)

    # Screener export: Sales = 500, Net Profit = 100, EPS = 10
    (settings.raw_dir / sym).mkdir(parents=True)
    make_screener_xlsx(
        settings.raw_dir / sym / f"{sym}_screener.xlsx",
        quarter_end,
        values={
            "sales": 500.0,
            "expenses": 400.0,
            "op_profit": 100.0,
            "opm": 0.2,
            "pbt": 120.0,
            "net_profit": 100.0,
            "eps": 10.0,
        },
    )

    # Our extracted figures match exactly (should produce "match" status).
    with connect() as con:
        upsert_figure(
            con,
            sym,
            quarter,
            ExtractedFigure(
                name="revenue_from_operations",
                value=500.0,
                unit_as_reported="Rs. Crore",
                basis="consolidated",
                page=3,
                source_text="Revenue from Operations 500",
                status="verified",
            ),
        )
        upsert_figure(
            con,
            sym,
            quarter,
            ExtractedFigure(
                name="profit_after_tax",
                value=100.0,
                unit_as_reported="Rs. Crore",
                basis="consolidated",
                page=3,
                source_text="Profit after tax 100",
                status="verified",
            ),
        )

    rows = validate_symbol(sym)
    by_name = {r.name: r for r in rows}
    assert by_name["revenue_from_operations"].status == "match"
    assert by_name["profit_after_tax"].status == "match"

    # Report CSV should exist.
    report = settings.reports_dir / f"validation_{sym}.csv"
    assert report.exists()
    text = report.read_text()
    assert "revenue_from_operations" in text
    assert "match" in text
