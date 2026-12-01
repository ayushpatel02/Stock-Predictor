"""Pydantic data models shared across the pipeline."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

DocType = Literal["results", "transcript"]
Basis = Literal["consolidated", "standalone"]
ChunkType = Literal["text", "table"]
# "suspect" = found on its stated page, but it contradicts the filing's own
# arithmetic or carries OCR-corrupted digits. Never silently "verified".
FigureStatus = Literal["verified", "unverified", "suspect"]
ValidationStatus = Literal["match", "mismatch", "missing"]

FIGURE_NAMES = (
    "revenue_from_operations",
    "total_income",
    "ebitda",
    "profit_before_tax",
    "profit_after_tax",
    "basic_eps",
    "diluted_eps",
)


class Chunk(BaseModel):
    """A single chunk of text or a table extracted from a PDF page."""

    doc_id: str
    symbol: str
    quarter: str
    doc_type: DocType
    page: int
    chunk_type: ChunkType
    content: str


class ExtractedFigure(BaseModel):
    """One financial figure extracted from a results PDF."""

    name: str
    value: float | None
    unit_as_reported: str | None = None
    basis: Basis | None = None
    page: int | None = None
    source_text: str | None = None
    status: FigureStatus = "verified"

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        if v not in FIGURE_NAMES:
            raise ValueError(f"name must be one of {FIGURE_NAMES}")
        return v


class ExtractedFigures(BaseModel):
    """Container for the full set of figures returned by the LLM."""

    revenue_from_operations: ExtractedFigure | None = None
    total_income: ExtractedFigure | None = None
    ebitda: ExtractedFigure | None = None
    profit_before_tax: ExtractedFigure | None = None
    profit_after_tax: ExtractedFigure | None = None
    basic_eps: ExtractedFigure | None = None
    diluted_eps: ExtractedFigure | None = None

    def as_list(self) -> list[ExtractedFigure]:
        out: list[ExtractedFigure] = []
        for name in FIGURE_NAMES:
            fig = getattr(self, name)
            if fig is not None:
                out.append(fig)
        return out


class ValidationRow(BaseModel):
    """One row in the validation report."""

    symbol: str
    quarter: str
    name: str
    extracted_value: float | None
    screener_value: float | None
    diff_pct: float | None
    status: ValidationStatus
    page: int | None = None


class RatioRow(BaseModel):
    """One computed growth ratio."""

    symbol: str
    quarter: str
    metric: str
    qoq: float | None = None
    yoy: float | None = None
