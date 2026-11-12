"""Tests for the filename matcher and the PDF discovery walk.

PDF parsing itself needs Docling; we skip that integration unless Docling is
importable in the test environment.
"""
from __future__ import annotations

import importlib

import pytest

from src.ingest import FILE_RE, discover, parse_file


def test_filename_regex_accepts_canonical():
    m = FILE_RE.match("INFY_Q2FY27_results.pdf")
    assert m is not None
    assert m.group("symbol") == "INFY"
    assert m.group("quarter") == "Q2FY27"
    assert m.group("doc_type") == "results"


def test_filename_regex_rejects_bad_names():
    bad = [
        "infy_results.pdf",        # no quarter
        "INFY_Q5FY27_results.pdf",  # bad quarter
        "INFY_Q2FY27.pdf",          # no doc type
        "INFY_Q2FY27_results.PDF.bak",
    ]
    for name in bad:
        assert FILE_RE.match(name) is None, name


def test_filename_regex_accepts_transcript_and_mixed_case():
    m = FILE_RE.match("LTF_Q1FY26_transcript.pdf")
    assert m and m.group("doc_type") == "transcript"


def test_discover_walks_raw(_isolated_data_dir, make_pdf):
    from src.config import settings

    (settings.raw_dir / "INFY").mkdir(parents=True)
    make_pdf(settings.raw_dir / "INFY" / "INFY_Q2FY27_results.pdf", [["x"]])
    make_pdf(settings.raw_dir / "INFY" / "INFY_bad_name.pdf", [["x"]])

    found = discover()
    names = [f.path.name for f in found]
    assert "INFY_Q2FY27_results.pdf" in names
    assert "INFY_bad_name.pdf" not in names


@pytest.mark.skipif(
    importlib.util.find_spec("docling") is None, reason="docling not installed"
)
def test_parse_file_round_trip(_isolated_data_dir, make_pdf):
    from src.config import settings
    from src.ingest import DiscoveredFile

    pdf = make_pdf(
        settings.raw_dir / "INFY" / "INFY_Q2FY27_results.pdf",
        [["Hello world", "Revenue 123 Cr"]],
    )
    d = DiscoveredFile(path=pdf, symbol="INFY", quarter="Q2FY27", doc_type="results")
    out = parse_file(d, force=True)
    assert out.exists()
    import json

    chunks = json.loads(out.read_text())
    assert isinstance(chunks, list)
    assert all("page" in c for c in chunks)
