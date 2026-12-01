"""Shared pytest fixtures: isolated data dir, synthetic PDF/Excel builders.

Every test gets its own data dir under tmp_path so the fixtures never pollute
the real user data under ./data/.
"""
from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    """Redirect src.config.settings to a tmp data dir for each test.

    Modules in src/ import `settings` by name at import time, so we
    mutate the existing singleton in place instead of replacing it.
    """
    data_dir = tmp_path / "data"
    (data_dir / "raw").mkdir(parents=True)
    (data_dir / "parsed").mkdir(parents=True)
    (data_dir / "reports").mkdir(parents=True)

    from src import config as config_module

    monkeypatch.setattr(config_module.settings, "data_dir", data_dir)
    monkeypatch.setattr(config_module.settings, "duckdb_path", data_dir / "store.duckdb")
    monkeypatch.setattr(config_module.settings, "llm_cache_dir", data_dir / "llm_cache")
    yield data_dir


@pytest.fixture
def make_pdf():
    """Return a function that writes a tiny results-style PDF."""
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas
    except ImportError:  # pragma: no cover
        pytest.skip("reportlab not installed")

    def _make(path: Path, pages: list[list[str]]) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        c = canvas.Canvas(str(path), pagesize=A4)
        for page_lines in pages:
            y = 800
            for line in page_lines:
                c.drawString(72, y, line)
                y -= 16
            c.showPage()
        c.save()
        return path

    return _make


@pytest.fixture
def make_screener_xlsx():
    """Return a function that writes a Screener-style Excel export."""
    import pandas as pd

    def _make(path: Path, quarter_end: date, values: dict[str, float]) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Build a sheet whose layout matches what validate.py expects:
        # row 0: company header (ignored)
        # row 1: "Quarters"
        # row 2: date headers (col 0 blank, col 1 = quarter_end)
        # row 3+: metric rows starting at col 0 with label, col 1 with value
        rows = [
            ["Company", None],
            ["Quarters", None],
            [None, datetime.combine(quarter_end, datetime.min.time())],
            ["Sales", values.get("sales")],
            ["Expenses", values.get("expenses", 0)],
            ["Operating Profit", values.get("op_profit", 0)],
            ["OPM", values.get("opm", 0)],
            ["Profit before tax", values.get("pbt")],
            ["Net Profit", values.get("net_profit")],
            ["EPS", values.get("eps")],
        ]
        df = pd.DataFrame(rows)
        with pd.ExcelWriter(path, engine="openpyxl") as w:
            df.to_excel(w, sheet_name="Data Sheet", header=False, index=False)
        return path

    return _make
