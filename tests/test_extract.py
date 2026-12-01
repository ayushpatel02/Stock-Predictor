"""Extraction tests — mock src.llm so no network calls are made."""
from __future__ import annotations

import json
from pathlib import Path

from src import extract as extract_module
from src.models import ExtractedFigure, ExtractedFigures


def _write_parsed(symbol: str, quarter: str, doc_type: str, chunks: list[dict]) -> None:
    from src.config import settings

    out_dir = settings.parsed_dir / symbol
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{symbol}_{quarter}_{doc_type}.json").write_text(json.dumps(chunks))


def test_extract_unit_conversion_to_crore(monkeypatch):
    """A figure reported in 'Lakh' is converted to crore before being stored."""
    _write_parsed(
        "INFY",
        "Q2FY27",
        "results",
        [
            {
                "doc_id": "INFY_Q2FY27_results",
                "symbol": "INFY",
                "quarter": "Q2FY27",
                "doc_type": "results",
                "page": 1,
                "chunk_type": "table",
                "content": "Revenue 50000 (in Lakh) | Net Profit 10000",
            }
        ],
    )

    def fake_llm(prompt, schema):  # noqa: ARG001
        return ExtractedFigures(
            revenue_from_operations=ExtractedFigure(
                name="revenue_from_operations",
                value=50000.0,
                unit_as_reported="Lakh",
                basis="consolidated",
                page=1,
                source_text="Revenue 50000 (in Lakh)",
                status="verified",
            ),
            profit_after_tax=ExtractedFigure(
                name="profit_after_tax",
                value=10000.0,
                unit_as_reported="Lakh",
                basis="consolidated",
                page=1,
                source_text="Net Profit 10000",
                status="verified",
            ),
        )

    monkeypatch.setattr(extract_module, "complete_json", fake_llm)

    from src.extract import extract_figures_for_doc

    figs = extract_figures_for_doc("INFY", "Q2FY27")
    by_name = {f.name: f for f in figs}
    # 50000 lakh = 500 crore
    assert abs(by_name["revenue_from_operations"].value - 500.0) < 1e-6
    assert abs(by_name["profit_after_tax"].value - 100.0) < 1e-6


def test_extract_marks_unverified_when_source_text_absent(monkeypatch):
    _write_parsed(
        "INFY",
        "Q2FY27",
        "results",
        [
            {
                "doc_id": "INFY_Q2FY27_results",
                "symbol": "INFY",
                "quarter": "Q2FY27",
                "doc_type": "results",
                "page": 1,
                "chunk_type": "table",
                "content": "Revenue 100 (Rs. Crore)",
            }
        ],
    )

    def fake_llm(prompt, schema):  # noqa: ARG001
        return ExtractedFigures(
            revenue_from_operations=ExtractedFigure(
                name="revenue_from_operations",
                value=100.0,
                unit_as_reported="Rs. Crore",
                basis="consolidated",
                page=1,
                source_text="This string does not appear anywhere in the chunk",
                status="verified",
            ),
        )

    monkeypatch.setattr(extract_module, "complete_json", fake_llm)

    from src.extract import extract_figures_for_doc

    figs = extract_figures_for_doc("INFY", "Q2FY27")
    assert figs[0].status == "unverified"


def test_extract_eps_is_not_unit_converted(monkeypatch):
    _write_parsed(
        "INFY",
        "Q2FY27",
        "results",
        [
            {
                "doc_id": "INFY_Q2FY27_results",
                "symbol": "INFY",
                "quarter": "Q2FY27",
                "doc_type": "results",
                "page": 2,
                "chunk_type": "table",
                "content": "Basic EPS (Rs.) 15.20",
            }
        ],
    )

    def fake_llm(prompt, schema):  # noqa: ARG001
        return ExtractedFigures(
            basic_eps=ExtractedFigure(
                name="basic_eps",
                value=15.20,
                unit_as_reported="Rs.",
                basis="consolidated",
                page=2,
                source_text="Basic EPS (Rs.) 15.20",
                status="verified",
            ),
        )

    monkeypatch.setattr(extract_module, "complete_json", fake_llm)

    from src.extract import extract_figures_for_doc

    figs = extract_figures_for_doc("INFY", "Q2FY27")
    # EPS must NOT be divided by 10_000_000 (rupee → crore). It stays as 15.20.
    assert figs[0].value == 15.20


def test_extract_missing_parsed_doc_does_not_crash():
    from src.extract import extract_figures_for_doc

    figs = extract_figures_for_doc("NOPE", "Q1FY27")
    assert figs == []


def test_ocr_corrupted_figure_is_suspect_not_verified(monkeypatch):
    """A 1000x OCR error must never be stamped "verified".

    The danger is that source-text verification PASSES: the page really does
    say "24.609", so the figure looks confirmed while being three orders of
    magnitude wrong. Real corruption from Vedanta's Q1FY27 scan.
    """
    _write_parsed(
        "VEDL",
        "Q1FY27",
        "results",
        [
            {
                "doc_id": "VEDL_Q1FY27_results",
                "symbol": "VEDL",
                "quarter": "Q1FY27",
                "doc_type": "results",
                "page": 19,
                "chunk_type": "table",
                "content": "Total income 24.609",
            }
        ],
    )

    def fake_llm(prompt, schema):  # noqa: ARG001
        return ExtractedFigures(
            total_income=ExtractedFigure(
                name="total_income",
                value=24.609,
                unit_as_reported="Rs. Crore",
                basis="consolidated",
                page=19,
                source_text="Total income 24.609",
                status="verified",
            ),
        )

    monkeypatch.setattr(extract_module, "complete_json", fake_llm)

    from src.extract import extract_figures_for_doc

    figs = extract_figures_for_doc("VEDL", "Q1FY27")
    assert figs[0].status == "suspect", "OCR-corrupted digits must downgrade it"


def test_profit_exceeding_income_marks_figures_suspect(monkeypatch):
    """Figures that contradict each other are suspect even with clean digits."""
    _write_parsed(
        "ACME",
        "Q1FY27",
        "results",
        [
            {
                "doc_id": "ACME_Q1FY27_results",
                "symbol": "ACME",
                "quarter": "Q1FY27",
                "doc_type": "results",
                "page": 1,
                "chunk_type": "table",
                "content": "Total income 100 Profit after tax 5000",
            }
        ],
    )

    def fake_llm(prompt, schema):  # noqa: ARG001
        return ExtractedFigures(
            total_income=ExtractedFigure(
                name="total_income", value=100.0, page=1,
                source_text="Total income 100", status="verified",
            ),
            profit_after_tax=ExtractedFigure(
                name="profit_after_tax", value=5000.0, page=1,
                source_text="Profit after tax 5000", status="verified",
            ),
        )

    monkeypatch.setattr(extract_module, "complete_json", fake_llm)

    from src.extract import extract_figures_for_doc

    figs = extract_figures_for_doc("ACME", "Q1FY27")
    assert all(f.status == "suspect" for f in figs)


def test_clean_figures_stay_verified(monkeypatch):
    """The checks must not downgrade a sound extraction."""
    _write_parsed(
        "ACME",
        "Q2FY27",
        "results",
        [
            {
                "doc_id": "ACME_Q2FY27_results",
                "symbol": "ACME",
                "quarter": "Q2FY27",
                "doc_type": "results",
                "page": 3,
                "chunk_type": "table",
                "content": "Revenue from operations 23,731 Total income 24,609",
            }
        ],
    )

    def fake_llm(prompt, schema):  # noqa: ARG001
        return ExtractedFigures(
            revenue_from_operations=ExtractedFigure(
                name="revenue_from_operations", value=23731.0, page=3,
                source_text="Revenue from operations 23,731", status="verified",
            ),
            total_income=ExtractedFigure(
                name="total_income", value=24609.0, page=3,
                source_text="Total income 24,609", status="verified",
            ),
        )

    monkeypatch.setattr(extract_module, "complete_json", fake_llm)

    from src.extract import extract_figures_for_doc

    figs = extract_figures_for_doc("ACME", "Q2FY27")
    assert all(f.status == "verified" for f in figs)
