"""PDF discovery and parsing with Docling.

Walks data/raw/<SYMBOL>/, matches file names against the expected pattern,
parses each PDF into page-anchored chunks, and writes
data/parsed/<SYMBOL>/<file>.json.
"""
from __future__ import annotations

import hashlib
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


def _docling_chunks(pdf_path: Path) -> list[tuple[int, str, str]]:
    """Return a list of (page, chunk_type, content) tuples for `pdf_path`.

    Tables are kept as Markdown. Text is one chunk per page.

    Docling's public API evolves; we try the current (as of 2.x) DocumentConverter.
    """
    try:
        from docling.document_converter import DocumentConverter  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "docling is not installed. Install from requirements.txt."
        ) from exc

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
        raw_chunks = _docling_chunks(f.path)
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
        logger.info("parsed %s → %s (%d chunks)", f.path.name, out_path, len(chunks))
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
        except Exception as exc:  # noqa: BLE001
            logger.exception("failed to parse %s", f.path)
            errors.append(f"{f.path}: {exc}")

    return {"processed": processed, "skipped": skipped, "errors": errors, "found": len(files)}


# Expose dataclass fields for CLI reporting
def discovered_to_dict(d: DiscoveredFile) -> dict:
    return {**asdict(d), "path": str(d.path)}
