"""Parsing tests that run everywhere.

The docling round-trip test can only run where docling is installed, so the
real PDF path went untested in most environments. pdfplumber is pure Python,
so these exercise actual PDF parsing on every machine and in CI.
"""
from __future__ import annotations

import pytest

from src.ingest import _extract_chunks, _pdfplumber_chunks, _rows_to_markdown


@pytest.fixture
def results_pdf(tmp_path):
    """A one-page filing laid out like a real quarterly results statement."""
    reportlab = pytest.importorskip("reportlab")  # noqa: F841
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

    path = tmp_path / "filing.pdf"
    rows = [
        [
            "Particulars",
            "Quarter ended 30.09.2026",
            "Quarter ended 30.06.2026",
            "Quarter ended 30.09.2025",
        ],
        ["Revenue from operations", "23,731.00", "22,100.00", "20,450.00"],
        ["Total income", "24,609.00", "22,980.00", "21,180.00"],
        ["Profit before tax", "8,000.00", "7,400.00", "6,900.00"],
        ["Profit for the period", "5,294.00", "4,900.00", "4,550.00"],
    ]
    table = Table(rows)
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
    SimpleDocTemplate(str(path), pagesize=A4).build(
        [Paragraph("In Rs. crore, except per share data", getSampleStyleSheet()["Normal"]), table]
    )
    return path


def test_finds_the_results_table(results_pdf):
    chunks = _pdfplumber_chunks(results_pdf)
    tables = [c for c in chunks if c[1] == "table"]
    assert tables, "a results statement must yield at least one table chunk"


def test_every_chunk_carries_a_page_number(results_pdf):
    for page, _, _ in _pdfplumber_chunks(results_pdf):
        assert isinstance(page, int) and page >= 1


def test_comparative_columns_survive_parsing(results_pdf):
    """The validation design depends on prior-period columns reaching the LLM."""
    table = next(c[2] for c in _pdfplumber_chunks(results_pdf) if c[1] == "table")
    assert "30.09.2026" in table  # current quarter
    assert "30.06.2026" in table  # preceding quarter
    assert "30.09.2025" in table  # year-ago quarter


def test_values_keep_their_thousands_separators(results_pdf):
    """A comma turning into a decimal point here would be the OCR bug class."""
    table = next(c[2] for c in _pdfplumber_chunks(results_pdf) if c[1] == "table")
    assert "23,731.00" in table
    assert "23.731" not in table


def test_dispatcher_reports_which_reader_ran(results_pdf):
    chunks, reader = _extract_chunks(results_pdf)
    assert chunks
    assert reader in {"docling", "pdfplumber"}


def test_dispatcher_falls_back_when_docling_raises(results_pdf, monkeypatch):
    """A docling failure must not stop parsing."""
    import src.ingest as ingest

    monkeypatch.setattr(
        ingest.importlib.util, "find_spec", lambda name: object() if name == "docling" else None
    )

    def boom(_path):
        raise RuntimeError("model did not load")

    monkeypatch.setattr(ingest, "_docling_chunks", boom)

    chunks, reader = _extract_chunks(results_pdf)
    assert reader == "pdfplumber"
    assert chunks, "fallback must still produce chunks"


# ---------- markdown rendering ----------


def test_rows_render_as_a_markdown_table():
    md = _rows_to_markdown([["A", "B"], ["1", "2"]])
    assert md.splitlines() == ["| A | B |", "| --- | --- |", "| 1 | 2 |"]


def test_ragged_rows_are_padded_not_dropped():
    md = _rows_to_markdown([["A", "B", "C"], ["1"]])
    assert md.splitlines()[-1] == "| 1 |  |  |"


def test_none_cells_become_empty_strings():
    assert "| A |  |" in _rows_to_markdown([["A", None], ["1", "2"]])


def test_whitespace_runs_are_collapsed():
    """HTML/PDF indentation leaks runs of spaces that break label matching."""
    md = _rows_to_markdown([["Net Profit    for   the period"], ["1"]])
    assert "Net Profit for the period" in md


def test_entirely_empty_table_yields_nothing():
    assert _rows_to_markdown([[None, None], ["", ""]]) == ""


# ---------- non-PDF detection ----------


def test_html_error_page_saved_as_pdf_is_named_clearly(tmp_path):
    """curl against a bot-protected site saves the error page as .pdf.

    Verbatim shape of what infosys.com returned to a real download attempt.
    Without this check the failure surfaces as a pdfminer traceback that says
    nothing about the cause.
    """
    from src.ingest import NotAPdfError, _check_is_pdf

    bad = tmp_path / "INFY_Q2FY27_results.pdf"
    bad.write_bytes(
        b"<HTML><HEAD>\n<TITLE>Access Denied</TITLE>\n</HEAD><BODY>\n"
        b"<H1>Access Denied</H1>\nYou don't have permission to access "
        b"this server.<P>\n</BODY></HTML>\n"
    )

    with pytest.raises(NotAPdfError) as exc:
        _check_is_pdf(bad)

    message = str(exc.value)
    assert "is not a PDF" in message
    assert "HTML page" in message
    assert "browser" in message, "must say how to get the real file"


def test_truncated_or_empty_file_is_rejected(tmp_path):
    from src.ingest import NotAPdfError, _check_is_pdf

    empty = tmp_path / "x.pdf"
    empty.write_bytes(b"")
    with pytest.raises(NotAPdfError):
        _check_is_pdf(empty)


def test_a_real_pdf_passes(results_pdf):
    from src.ingest import _check_is_pdf

    _check_is_pdf(results_pdf)  # must not raise


def test_parse_all_reports_the_reason_without_a_traceback(tmp_path, monkeypatch):
    """The bad file is reported as an error, and parsing continues."""
    from src.config import settings
    from src.ingest import parse_all

    (settings.raw_dir / "INFY").mkdir(parents=True, exist_ok=True)
    (settings.raw_dir / "INFY" / "INFY_Q2FY27_results.pdf").write_bytes(
        b"<html><body>Access Denied</body></html>"
    )

    result = parse_all(symbol="INFY")

    assert result["processed"] == 0
    assert len(result["errors"]) == 1
    assert "is not a PDF" in result["errors"][0]
