"""PDF discovery and parsing with Docling.

Walks data/raw/<SYMBOL>/, matches file names against the expected pattern,
parses each PDF into page-anchored chunks, and writes
data/parsed/<SYMBOL>/<file>.json.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import re
from dataclasses import dataclass, asdict
from pathlib import Path

from src.config import settings
from src.models import Chunk, DocType
from src.store import connect, mark_parsed, get_parsed_hash

logger = logging.getLogger(__name__)

# FILENAME pattern:   <SYMBOL>_Q<1-4>FY<2 digits>_(results|transcript).pdf
# e.g. INFY_Q2FY27_results.pdf
FILE_RE = re.compile(
    r"^(?P<symbol>[A-Z][A-Z0-9]*)"
    r"_(?P<quarter>Q[1-4]FY\d{2})"
    r"_(?P<doc_type>results|transcript)\.pdf$",
    re.IGNORECASE,
)


@dataclass
class DiscoveredFile:
    path: Path
    symbol: str
    quarter: str
    doc_type: DocType


class NotAPdfError(ValueError):
    """The file does not start with %PDF-, so no reader can open it."""


def _check_is_pdf(path: Path) -> None:
    """Raise NotAPdfError with a useful message if `path` is not a PDF.

    Downloading a filing with curl from a site that blocks non-browser clients
    saves the error page under the .pdf name. Without this check the failure
    surfaces as a pdfminer traceback, which says nothing about the real cause.
    """
    with path.open("rb") as fh:
        head = fh.read(1024)
    if head.startswith(b"%PDF-"):
        return

    size = path.stat().st_size
    lowered = head.lower()
    if b"<html" in lowered or b"<!doctype html" in lowered:
        detail = (
            " It is an HTML page, which usually means the download returned an "
            "error page instead of the file. Sites that block automated "
            "downloads need the file fetched from a browser."
        )
    else:
        detail = ""
    raise NotAPdfError(f"{path.name} is not a PDF ({size:,} bytes).{detail}")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def discover(raw_dir: Path | None = None) -> list[DiscoveredFile]:
    """Find PDFs under raw_dir that match the naming pattern.

    Log and skip any PDF whose name does not match.
    """
    root = raw_dir if raw_dir is not None else settings.raw_dir
    out: list[DiscoveredFile] = []
    if not root.exists():
        logger.warning("raw dir does not exist: %s", root)
        return out
    for pdf in sorted(root.rglob("*.pdf")):
        m = FILE_RE.match(pdf.name)
        if not m:
            logger.warning("skipping unrecognised file name: %s", pdf)
            continue
        out.append(
            DiscoveredFile(
                path=pdf,
                symbol=m.group("symbol").upper(),
                quarter=m.group("quarter").upper(),
                doc_type=m.group("doc_type").lower(),  # type: ignore[arg-type]
            )
        )
    return out


def _rows_to_markdown(rows: list[list[str | None]]) -> str:
    """Render extracted table rows as a Markdown table.

    Keeps the same shape Docling produces, so downstream code does not care
    which reader found the table.
    """
    cleaned = [
        [" ".join((cell or "").split()) for cell in row]
        for row in rows
        if any(cell and cell.strip() for cell in row)
    ]
    if not cleaned:
        return ""
    width = max(len(r) for r in cleaned)
    cleaned = [r + [""] * (width - len(r)) for r in cleaned]
    header, *body = cleaned
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
    ]
    lines += ["| " + " | ".join(r) + " |" for r in body]
    return "\n".join(lines)


def _pdfplumber_chunks(pdf_path: Path) -> list[tuple[int, str, str]]:
    """Parse with pdfplumber: pure Python, no system binaries, no ML model.

    This is the baseline reader. It is deterministic, so a page either yields
    its table or it does not — there is no model that can decline to answer.
    """
    try:
        import pdfplumber  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "No PDF reader available. Install pdfplumber (pip install pdfplumber)."
        ) from exc

    chunks: list[tuple[int, str, str]] = []
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page_no, page in enumerate(pdf.pages, start=1):
            for rows in page.extract_tables():
                md = _rows_to_markdown(rows)
                if md:
                    chunks.append((page_no, "table", md))
            text = page.extract_text() or ""
            if text.strip():
                chunks.append((page_no, "text", text.strip()))
    return chunks


def _extract_chunks(pdf_path: Path) -> tuple[list[tuple[int, str, str]], str]:
    """Parse `pdf_path` with the best available reader.

    Docling detects layout better when it is installed, but it is a heavy
    optional dependency and its model can fail on a given document. Either
    way pdfplumber takes over, so parsing never depends on docling being
    present or on its model succeeding.

    Returns (chunks, reader_name).
    """
    if importlib.util.find_spec("docling") is not None:
        try:
            return _docling_chunks(pdf_path), "docling"
        except Exception as exc:  # noqa: BLE001 - any docling failure falls back
            logger.warning(
                "docling failed on %s (%s); falling back to pdfplumber",
                pdf_path.name,
                exc,
            )
    return _pdfplumber_chunks(pdf_path), "pdfplumber"


def _docling_chunks(pdf_path: Path) -> list[tuple[int, str, str]]:
    """Return a list of (page, chunk_type, content) tuples for `pdf_path`.

    Tables are kept as Markdown. Text is one chunk per page.

    Docling's public API evolves; we try the current (as of 2.x) DocumentConverter.
    """
    from docling.document_converter import DocumentConverter  # type: ignore

    converter = DocumentConverter()
    result = converter.convert(str(pdf_path))
    doc = result.document

    chunks: list[tuple[int, str, str]] = []

    # Tables: each with provenance → page
    for table in getattr(doc, "tables", []):
        page = _first_page_of(table)
        try:
            md = table.export_to_markdown()  # type: ignore[attr-defined]
        except Exception:  # pragma: no cover
            md = str(table)
        if md and md.strip():
            chunks.append((page or 1, "table", md.strip()))

    # Text: group text items by page
    text_by_page: dict[int, list[str]] = {}
    for item in getattr(doc, "texts", []):
        page = _first_page_of(item) or 1
        text = getattr(item, "text", "") or ""
        if text.strip():
            text_by_page.setdefault(page, []).append(text.strip())
    for page in sorted(text_by_page):
        chunks.append((page, "text", "\n".join(text_by_page[page])))

    return chunks


def _first_page_of(item) -> int | None:
    """Pull a page number out of a Docling item's provenance."""
    prov = getattr(item, "prov", None)
    if not prov:
        return None
    try:
        first = prov[0]
    except (IndexError, TypeError):
        return None
    page = getattr(first, "page_no", None) or getattr(first, "page", None)
    try:
        return int(page) if page is not None else None
    except (TypeError, ValueError):
        return None


def parse_file(f: DiscoveredFile, *, force: bool = False) -> Path:
    """Parse one PDF into a JSON file. Returns the output path.

    Skips if the file has already been parsed with the same hash and --force
    was not given.
    """
    _check_is_pdf(f.path)

    out_dir = settings.parsed_dir / f.symbol
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / (f.path.stem + ".json")

    sha = _sha256(f.path)
    with connect() as con:
        previous = get_parsed_hash(con, str(f.path))
        if not force and previous == sha and out_path.exists():
            logger.info("skip (unchanged): %s", f.path.name)
            return out_path

        doc_id = f"{f.symbol}_{f.quarter}_{f.doc_type}"
        raw_chunks, reader = _extract_chunks(f.path)
        chunks = [
            Chunk(
                doc_id=doc_id,
                symbol=f.symbol,
                quarter=f.quarter,
                doc_type=f.doc_type,
                page=page,
                chunk_type=ctype,  # type: ignore[arg-type]
                content=content,
            )
            for page, ctype, content in raw_chunks
        ]
        out_path.write_text(
            json.dumps([c.model_dump() for c in chunks], indent=2, ensure_ascii=False)
        )
        mark_parsed(con, str(f.path), sha)
        tables = sum(1 for c in chunks if c.chunk_type == "table")
        logger.info(
            "parsed %s with %s → %d chunks, %d tables",
            f.path.name,
            reader,
            len(chunks),
            tables,
        )
        if not tables:
            logger.warning(
                "%s produced no tables — extraction will find nothing. "
                "Is this a results statement, or a covering letter?",
                f.path.name,
            )
    return out_path


def load_parsed(symbol: str, quarter: str, doc_type: DocType) -> list[Chunk]:
    """Read back the parsed chunks for one document."""
    path = settings.parsed_dir / symbol / f"{symbol}_{quarter}_{doc_type}.json"
    if not path.exists():
        return []
    data = json.loads(path.read_text())
    return [Chunk(**d) for d in data]


def parse_all(symbol: str | None = None, *, force: bool = False) -> dict:
    """Parse every discovered PDF, optionally filtered by symbol."""
    files = discover()
    if symbol:
        sym = symbol.upper()
        files = [f for f in files if f.symbol == sym]

    processed = 0
    skipped = 0
    errors: list[str] = []
    for f in files:
        try:
            out = parse_file(f, force=force)
            if out.exists():
                processed += 1
        except NotAPdfError as exc:
            # A known, explainable cause: log the reason, not a traceback.
            logger.error("%s", exc)
            errors.append(str(exc))
        except Exception as exc:  # noqa: BLE001
            logger.exception("failed to parse %s", f.path)
            errors.append(f"{f.path}: {exc}")

    return {"processed": processed, "skipped": skipped, "errors": errors, "found": len(files)}


# Expose dataclass fields for CLI reporting
def discovered_to_dict(d: DiscoveredFile) -> dict:
    return {**asdict(d), "path": str(d.path)}
