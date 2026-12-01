"""DuckDB round-trip tests."""
from src.models import ExtractedFigure
from src.store import connect, fetch_figures, get_parsed_hash, mark_parsed, upsert_figure


def test_upsert_and_fetch():
    with connect() as con:
        upsert_figure(
            con,
            "INFY",
            "Q2FY27",
            ExtractedFigure(
                name="revenue_from_operations",
                value=500.0,
                unit_as_reported="Rs. Crore",
                basis="consolidated",
                page=3,
                source_text="Revenue 500",
                status="verified",
            ),
        )
        rows = fetch_figures(con, symbol="INFY")
        assert len(rows) == 1
        assert rows[0]["value"] == 500.0


def test_mark_parsed_round_trip():
    with connect() as con:
        mark_parsed(con, "/x/foo.pdf", "abc123")
        assert get_parsed_hash(con, "/x/foo.pdf") == "abc123"
        mark_parsed(con, "/x/foo.pdf", "def456")
        assert get_parsed_hash(con, "/x/foo.pdf") == "def456"


def test_upsert_overwrites_same_key():
    with connect() as con:
        for v in (100.0, 200.0, 300.0):
            upsert_figure(
                con,
                "INFY",
                "Q2FY27",
                ExtractedFigure(
                    name="revenue_from_operations",
                    value=v,
                    status="verified",
                ),
            )
        rows = fetch_figures(con, symbol="INFY")
        assert len(rows) == 1
        assert rows[0]["value"] == 300.0
