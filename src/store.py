"""DuckDB access layer."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import duckdb

from src.config import settings
from src.models import ExtractedFigure

logger = logging.getLogger(__name__)


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS figures (
    symbol TEXT NOT NULL,
    quarter TEXT NOT NULL,
    name TEXT NOT NULL,
    value DOUBLE,
    unit_as_reported TEXT,
    basis TEXT,
    page INTEGER,
    source_text TEXT,
    status TEXT,
    PRIMARY KEY (symbol, quarter, name)
);

CREATE TABLE IF NOT EXISTS parsed_files (
    path TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL,
    parsed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


@contextmanager
def connect(db_path: Path | None = None) -> Iterator[duckdb.DuckDBPyConnection]:
    """Yield a DuckDB connection; create tables on first open."""
    path = db_path if db_path is not None else settings.duckdb_path
    _ensure_parent(path)
    con = duckdb.connect(str(path))
    try:
        con.execute(SCHEMA_SQL)
        yield con
    finally:
        con.close()


def upsert_figure(
    con: duckdb.DuckDBPyConnection, symbol: str, quarter: str, fig: ExtractedFigure
) -> None:
    con.execute(
        """
        INSERT OR REPLACE INTO figures
            (symbol, quarter, name, value, unit_as_reported, basis, page, source_text, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            symbol,
            quarter,
            fig.name,
            fig.value,
            fig.unit_as_reported,
            fig.basis,
            fig.page,
            fig.source_text,
            fig.status,
        ],
    )


def fetch_figures(
    con: duckdb.DuckDBPyConnection,
    symbol: str | None = None,
    quarter: str | None = None,
) -> list[dict]:
    sql = "SELECT symbol, quarter, name, value, basis, page, source_text, status FROM figures"
    conds: list[str] = []
    args: list[str] = []
    if symbol:
        conds.append("symbol = ?")
        args.append(symbol)
    if quarter:
        conds.append("quarter = ?")
        args.append(quarter)
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    sql += " ORDER BY symbol, quarter, name"
    rows = con.execute(sql, args).fetchall()
    cols = ["symbol", "quarter", "name", "value", "basis", "page", "source_text", "status"]
    return [dict(zip(cols, r)) for r in rows]


def mark_parsed(con: duckdb.DuckDBPyConnection, path: str, sha256: str) -> None:
    con.execute(
        "INSERT OR REPLACE INTO parsed_files (path, sha256) VALUES (?, ?)",
        [path, sha256],
    )


def get_parsed_hash(con: duckdb.DuckDBPyConnection, path: str) -> str | None:
    row = con.execute("SELECT sha256 FROM parsed_files WHERE path = ?", [path]).fetchone()
    return row[0] if row else None
