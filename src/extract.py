"""Figure extraction from parsed results PDFs.

Sends only the table chunks of a results PDF to the LLM and expects back
a structured ExtractedFigures object. Values are converted to INR crore
(except EPS, which stays in INR per share). Each stored figure records
its page and source_text, or status "unverified" when source_text cannot
be found in the source chunk.
"""
from __future__ import annotations

import logging
from typing import Iterable

from src.ingest import load_parsed
from src.llm import complete_json
from src.models import Chunk, ExtractedFigure, ExtractedFigures, FIGURE_NAMES
from src.sanity import check_arithmetic, looks_ocr_corrupted
from src.store import connect, upsert_figure

logger = logging.getLogger(__name__)


EPS_FIGURES = {"basic_eps", "diluted_eps"}


def _unit_factor(unit_as_reported: str | None) -> float:
    """Factor to convert a reported value to INR crore.

    lakh -> /100, million/mn -> /10, crore -> 1, rupees -> /10_000_000.
    An unknown or missing unit is treated as crore (the default Indian filings unit).
    """
    if not unit_as_reported:
        return 1.0
    u = unit_as_reported.lower()
    if "crore" in u or "cr." in u or u.strip() == "cr":
        return 1.0
    if "lakh" in u or "lac" in u:
        return 1.0 / 100.0
    if "million" in u or " mn" in u or u.strip() == "mn":
        return 1.0 / 10.0
    if "billion" in u or " bn" in u or u.strip() == "bn":
        return 100.0  # 1 billion = 100 crore
    if "rupee" in u or u.strip() in {"rs", "inr", "₹"}:
        return 1.0 / 10_000_000.0
    return 1.0


def _normalise_value(fig: ExtractedFigure) -> ExtractedFigure:
    """Convert fig.value to INR crore (or leave EPS alone)."""
    if fig.value is None:
        return fig
    if fig.name in EPS_FIGURES:
        return fig
    factor = _unit_factor(fig.unit_as_reported)
    return fig.model_copy(update={"value": fig.value * factor})


def _verify_source_text(
    fig: ExtractedFigure, chunks: Iterable[Chunk]
) -> ExtractedFigure:
    """Mark the figure "unverified" if its source_text is not on the recorded page."""
    if fig.value is None:
        return fig
    if not fig.source_text:
        return fig.model_copy(update={"status": "unverified"})
    needle = _simplify(fig.source_text)
    for ch in chunks:
        if ch.page == fig.page and needle and needle in _simplify(ch.content):
            return fig
    return fig.model_copy(update={"status": "unverified"})


def _simplify(s: str) -> str:
    return " ".join(s.split()).lower()


def _apply_sanity(figs: list[ExtractedFigure]) -> list[ExtractedFigure]:
    """Downgrade figures that contradict the filing or look OCR-corrupted.

    A figure found on its stated page is otherwise marked "verified", which
    would be badly misleading for a scanned filing where OCR reads a thousands
    separator as a decimal point: 24,609 becomes 24.609, a 1000x error whose
    source text matches perfectly.
    """
    values = {f.name: f.value for f in figs}
    arithmetic_failures = check_arithmetic(values)

    out: list[ExtractedFigure] = []
    for fig in figs:
        if fig.status == "unverified":
            out.append(fig)  # already the weaker claim; leave it
            continue

        bad_digits = looks_ocr_corrupted(fig.source_text)
        if bad_digits:
            logger.warning(
                "%s: source text carries OCR-corrupted digits %s",
                fig.name,
                bad_digits,
            )
            out.append(fig.model_copy(update={"status": "suspect"}))
            continue

        if arithmetic_failures and fig.name in values:
            out.append(fig.model_copy(update={"status": "suspect"}))
            continue

        out.append(fig)

    for failure in arithmetic_failures:
        logger.warning("arithmetic check failed: %s", failure)

    return out


def _build_prompt(symbol: str, quarter: str, table_chunks: list[Chunk]) -> str:
    """Build the LLM prompt. Each table is labelled with its page number."""
    header = (
        f"You are extracting financial figures from the {symbol} quarterly results PDF "
        f"for {quarter}. Use the consolidated column when available; otherwise use "
        "standalone. Units in Indian filings are usually 'in Rs. Crore' or 'in Lakh' — "
        "copy the unit text exactly into unit_as_reported. Do NOT convert. EPS stays in "
        "rupees per share. If a figure is not stated, return null. NEVER estimate or "
        "calculate a missing figure.\n\n"
        "Figures to extract (one each): "
        + ", ".join(FIGURE_NAMES)
        + ".\n\n"
        "For every figure returned, include:\n"
        "  - value: the number as printed (no unit conversion)\n"
        "  - unit_as_reported: e.g. 'Rs. Crore', 'Lakh', 'INR Million'\n"
        "  - basis: 'consolidated' or 'standalone'\n"
        "  - page: the page number the figure appears on (from the TABLE header below)\n"
        "  - source_text: the exact cell/row text containing the figure\n"
        "  - status: 'verified'\n\n"
        "TABLES (each labelled with its source page):\n"
    )
    body = "\n\n".join(
        f"--- PAGE {c.page} ---\n{c.content}" for c in table_chunks
    )
    return header + body


def extract_figures_for_doc(symbol: str, quarter: str) -> list[ExtractedFigure]:
    """Extract figures for one (symbol, quarter) results PDF and write to DB."""
    chunks = load_parsed(symbol, quarter, "results")
    if not chunks:
        logger.warning("no parsed results chunks for %s %s", symbol, quarter)
        return []
    tables = [c for c in chunks if c.chunk_type == "table"]
    if not tables:
        logger.warning("no table chunks for %s %s — skipping extraction", symbol, quarter)
        return []

    prompt = _build_prompt(symbol, quarter, tables)
    parsed = complete_json(prompt, ExtractedFigures)

    checked = _apply_sanity(
        [_verify_source_text(_normalise_value(f), chunks) for f in parsed.as_list()]
    )

    with connect() as con:
        for fig in checked:
            upsert_figure(con, symbol, quarter, fig)

    suspect = sum(1 for f in checked if f.status == "suspect")
    logger.info(
        "stored %d figures for %s %s (%d suspect)",
        len(checked),
        symbol,
        quarter,
        suspect,
    )
    return checked


def extract_all(symbol: str | None = None) -> dict:
    """Extract figures for every parsed results PDF, optionally filtered by symbol.

    Iterates over the on-disk parsed JSON files.
    """
    from src.config import settings  # local to keep ingest.py independent

    parsed_dir = settings.parsed_dir
    if not parsed_dir.exists():
        logger.warning("no parsed files directory yet: %s", parsed_dir)
        return {"processed": 0, "errors": []}

    processed = 0
    errors: list[str] = []
    for sym_dir in sorted(parsed_dir.iterdir()):
        if not sym_dir.is_dir():
            continue
        sym = sym_dir.name
        if symbol and sym != symbol.upper():
            continue
        for json_path in sorted(sym_dir.glob(f"{sym}_*_results.json")):
            stem = json_path.stem  # e.g. INFY_Q2FY27_results
            parts = stem.split("_")
            if len(parts) < 3:
                continue
            quarter = parts[1]
            try:
                extract_figures_for_doc(sym, quarter)
                processed += 1
            except Exception as exc:  # noqa: BLE001
                logger.exception("extraction failed for %s %s", sym, quarter)
                errors.append(f"{sym} {quarter}: {exc}")

    return {"processed": processed, "errors": errors}
