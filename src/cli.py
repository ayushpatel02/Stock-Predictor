"""Typer-based command-line interface.

Commands:
  parse     — discover & parse PDFs under data/raw/
  extract   — extract financial figures from results PDFs
  validate  — compare extracted figures with Screener.in exports
  ratios    — compute QoQ/YoY growth for revenue and PAT
  run-all   — do everything in order

Each command accepts --symbol to filter.
"""
from __future__ import annotations

import logging
import sys
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from src.extract import extract_all
from src.ingest import parse_all
from src.ratios import compute_growth_rows
from src.validate import validate_all

app = typer.Typer(help="Indian Stock Research Assistant — stage 1 CLI.")
console = Console()


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(levelname)-7s  %(name)s  %(message)s",
        stream=sys.stderr,
    )


@app.command()
def parse(
    symbol: Optional[str] = typer.Option(None, help="Only parse files for this symbol"),
    force: bool = typer.Option(False, "--force", help="Re-parse even if unchanged"),
) -> None:
    """Discover and parse all PDFs under data/raw/."""
    _setup_logging()
    r = parse_all(symbol=symbol, force=force)
    console.print(
        f"[green]parse:[/green] found={r['found']} processed={r['processed']} "
        f"errors={len(r['errors'])}"
    )
    for e in r["errors"]:
        console.print(f"  [red]{e}[/red]")


@app.command()
def extract(
    symbol: Optional[str] = typer.Option(None, help="Only extract for this symbol"),
) -> None:
    """Extract financial figures from parsed results PDFs."""
    _setup_logging()
    r = extract_all(symbol=symbol)
    console.print(
        f"[green]extract:[/green] processed={r['processed']} errors={len(r['errors'])}"
    )
    for e in r["errors"]:
        console.print(f"  [red]{e}[/red]")


@app.command()
def validate(
    symbol: Optional[str] = typer.Option(None, help="Only validate for this symbol"),
) -> None:
    """Compare extracted figures against Screener.in exports."""
    _setup_logging()
    r = validate_all(symbol=symbol)
    console.print(
        f"[green]validate:[/green] compared={r['total_compared']} "
        f"match={r['match_pct']:.1f}% mismatches={len(r['mismatches'])}"
    )
    if r["mismatches"]:
        t = Table(title="Mismatches")
        t.add_column("Symbol")
        t.add_column("Quarter")
        t.add_column("Metric")
        t.add_column("Extracted", justify="right")
        t.add_column("Screener", justify="right")
        t.add_column("Page", justify="right")
        for m in r["mismatches"][:50]:
            t.add_row(
                m["symbol"],
                m["quarter"],
                m["name"],
                f"{m['extracted']:.2f}" if m["extracted"] is not None else "-",
                f"{m['screener']:.2f}" if m["screener"] is not None else "-",
                str(m["page"] or ""),
            )
        console.print(t)


@app.command()
def ratios(
    symbol: Optional[str] = typer.Option(None, help="Only compute for this symbol"),
) -> None:
    """Compute QoQ and YoY growth for revenue and PAT."""
    _setup_logging()
    rows = compute_growth_rows(symbol=symbol)
    if not rows:
        console.print("[yellow]No figures stored yet. Run `extract` first.[/yellow]")
        return
    t = Table(title="Growth (QoQ / YoY)")
    t.add_column("Symbol")
    t.add_column("Quarter")
    t.add_column("Metric")
    t.add_column("QoQ %", justify="right")
    t.add_column("YoY %", justify="right")
    for r in rows:
        t.add_row(
            r.symbol,
            r.quarter,
            r.metric,
            f"{r.qoq * 100:.2f}" if r.qoq is not None else "-",
            f"{r.yoy * 100:.2f}" if r.yoy is not None else "-",
        )
    console.print(t)


@app.command("run-all")
def run_all(
    symbol: Optional[str] = typer.Option(None, help="Only run for this symbol"),
    force: bool = typer.Option(False, "--force", help="Re-parse even if unchanged"),
) -> None:
    """Run parse → extract → validate → ratios."""
    _setup_logging()
    console.rule("[bold]parse[/bold]")
    p = parse_all(symbol=symbol, force=force)
    console.print(f"parse: found={p['found']} processed={p['processed']}")

    console.rule("[bold]extract[/bold]")
    e = extract_all(symbol=symbol)
    console.print(f"extract: processed={e['processed']}")

    console.rule("[bold]validate[/bold]")
    v = validate_all(symbol=symbol)
    console.print(
        f"validate: compared={v['total_compared']} match={v['match_pct']:.1f}%"
    )

    console.rule("[bold]ratios[/bold]")
    rows = compute_growth_rows(symbol=symbol)
    console.print(f"ratios: {len(rows)} rows computed")


if __name__ == "__main__":
    app()
