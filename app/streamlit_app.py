"""Streamlit UI for the Indian Stock Research Assistant (stage 1).

Run:
    streamlit run app/streamlit_app.py

Shows:
  - Dashboard  — counts of parsed files / stored figures / validation results
  - Companies  — browse by symbol, view figures, growth and validation per quarter
  - Validation — per-symbol report with mismatches highlighted
  - Actions    — run parse / extract / validate / full pipeline from the browser
  - Upload     — drop a PDF or Screener xlsx into `data/raw/<SYMBOL>/`
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import time
from pathlib import Path

import pandas as pd
import streamlit as st

# Make `src.*` importable when run with `streamlit run app/streamlit_app.py`
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config import settings  # noqa: E402
from src.extract import extract_all  # noqa: E402
from src.ingest import FILE_RE, discover, parse_all  # noqa: E402
from src.ratios import compute_growth_rows  # noqa: E402
from src.store import connect, fetch_figures  # noqa: E402
from src.validate import validate_all  # noqa: E402


st.set_page_config(
    page_title="Indian Stock Research Assistant",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ──────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────
# provider -> (settings attribute, .env variable name, example model)
PROVIDERS: dict[str, tuple[str, str, str]] = {
    "anthropic": ("anthropic_api_key", "ANTHROPIC_API_KEY", "claude-opus-4-7"),
    "openai": ("openai_api_key", "OPENAI_API_KEY", "gpt-4o"),
    "gemini": ("google_api_key", "GOOGLE_API_KEY", "gemini-2.5-flash"),
}


def _apply_llm_override() -> None:
    """Re-apply UI-entered LLM settings on every rerun.

    Streamlit reruns the script top to bottom, and may reload modules, so the
    chosen provider is kept in session_state and pushed back onto `settings`
    rather than relying on the singleton holding a mutation.
    """
    saved = st.session_state.get("llm_override")
    if not saved:
        return
    settings.llm_provider = saved["provider"]
    settings.llm_model = saved["model"]
    if saved.get("key"):
        setattr(settings, PROVIDERS[saved["provider"]][0], saved["key"])


def _key_is_set(provider: str) -> bool:
    attr, env_name, _ = PROVIDERS[provider]
    return bool(getattr(settings, attr, "") or os.environ.get(env_name, ""))


def _write_env(updates: dict[str, str]) -> Path:
    """Update or append keys in .env, leaving every other line untouched."""
    env_path = ROOT / ".env"
    lines = env_path.read_text().splitlines() if env_path.exists() else []
    written: set[str] = set()
    out: list[str] = []
    for line in lines:
        name = line.split("=", 1)[0].strip() if "=" in line else None
        if name in updates:
            out.append(f"{name}={updates[name]}")
            written.add(name)
        else:
            out.append(line)
    for name, value in updates.items():
        if name not in written:
            out.append(f"{name}={value}")
    env_path.write_text("\n".join(out) + "\n")
    return env_path


def _parsed_counts(symbol: str, quarter: str, doc_type: str) -> tuple[int, int] | None:
    """Return (chunks, tables) for a parsed document, or None if not parsed."""
    path = settings.parsed_dir / symbol / f"{symbol}_{quarter}_{doc_type}.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return len(data), sum(1 for c in data if c.get("chunk_type") == "table")


def _discovered_frame(discovered) -> pd.DataFrame:
    """Discovered PDFs with what parsing actually got out of each one.

    The tables column is the one that matters: a filing that parses fine but
    yields no tables has nothing for extraction to work on, and that used to
    be invisible here.
    """
    rows = []
    for d in discovered:
        counts = _parsed_counts(d.symbol, d.quarter, d.doc_type)
        rows.append(
            {
                "symbol": d.symbol,
                "quarter": d.quarter,
                "type": d.doc_type,
                "file": d.path.name,
                "chunks": "—" if counts is None else counts[0],
                "tables": "—" if counts is None else counts[1],
            }
        )
    return pd.DataFrame(rows)


def _active_pdf_reader() -> str:
    return (
        "docling" if importlib.util.find_spec("docling") is not None else "pdfplumber"
    )


def _list_symbols_from_raw() -> list[str]:
    """Symbols discovery actually found, not the folder names under data/raw/.

    Discovery walks recursively and reads the symbol from the FILE name, so a
    folder is only an organising convenience. Listing folders here offered
    scopes that match nothing — picking one silently did nothing.
    """
    return sorted({d.symbol for d in discover()})


def _list_symbols_from_db() -> list[str]:
    with connect() as con:
        rows = con.execute("SELECT DISTINCT symbol FROM figures ORDER BY symbol").fetchall()
    return [r[0] for r in rows]


def _figures_df(symbol: str | None = None, quarter: str | None = None) -> pd.DataFrame:
    with connect() as con:
        rows = fetch_figures(con, symbol=symbol, quarter=quarter)
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows)


def _growth_df(symbol: str | None = None) -> pd.DataFrame:
    rows = compute_growth_rows(symbol=symbol)
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame([r.model_dump() for r in rows])


def _validation_df(symbol: str) -> pd.DataFrame:
    path = settings.reports_dir / f"validation_{symbol}.csv"
    if not path.exists():
        return pd.DataFrame()
    return pd.read_csv(path)


def _status_badge(status: str) -> str:
    """HTML colored dot for a status cell."""
    colors = {
        "match": "#16a34a",
        "mismatch": "#dc2626",
        "missing": "#64748b",
        "verified": "#16a34a",
        "unverified": "#f59e0b",
        "suspect": "#dc2626",
    }
    c = colors.get(status, "#64748b")
    return f'<span style="color:{c};font-weight:600">● {status}</span>'


# ──────────────────────────────────────────────────────────────────────
# Sidebar
# ──────────────────────────────────────────────────────────────────────
st.sidebar.title("📊 Research Assistant")
st.sidebar.caption("Indian stock results & transcripts")

PAGES = ["Dashboard", "Companies", "Validation", "Actions", "Upload"]
page = st.sidebar.radio("Navigation", PAGES, label_visibility="collapsed")

_apply_llm_override()

st.sidebar.divider()
_current = settings.llm_provider.lower()
_ok = _key_is_set(_current) if _current in PROVIDERS else False
with st.sidebar.expander(
    f"{'🟢' if _ok else '🔴'} LLM — {_current}", expanded=not _ok
):
    if not _ok:
        st.caption("Extract needs a key. Parse, validate and ratios do not.")

    provider = st.selectbox(
        "Provider",
        list(PROVIDERS),
        index=list(PROVIDERS).index(_current) if _current in PROVIDERS else 0,
    )
    attr, env_name, example = PROVIDERS[provider]

    model = st.text_input(
        "Model",
        value=settings.llm_model if provider == _current else example,
        placeholder=example,
    )
    key = st.text_input(
        "API key",
        type="password",
        placeholder="paste to set, leave blank to keep current",
    )

    if st.button("Use for this session", use_container_width=True):
        st.session_state["llm_override"] = {
            "provider": provider,
            "model": model.strip() or example,
            "key": key.strip(),
        }
        _apply_llm_override()
        st.success(f"Using {provider}")
        st.rerun()

    if st.button("Save to .env", use_container_width=True):
        if not key.strip():
            st.warning("Enter a key first — nothing was written.")
        else:
            path = _write_env(
                {
                    "LLM_PROVIDER": provider,
                    "LLM_MODEL": model.strip() or example,
                    env_name: key.strip(),
                }
            )
            st.session_state["llm_override"] = {
                "provider": provider,
                "model": model.strip() or example,
                "key": key.strip(),
            }
            _apply_llm_override()
            st.success(f"Written to {path.name}")

    st.caption(
        "The key stays in this app unless you save it. `.env` is git-ignored. "
        "Anyone who can reach this page can use the key, so keep the app on "
        "localhost."
    )

st.sidebar.divider()
_reader = _active_pdf_reader()
st.sidebar.markdown(f"**PDF reader** · `{_reader}`")
st.sidebar.caption(
    "pdfplumber is the baseline and needs no extra install. "
    "`pip install docling` adds better layout detection on awkward PDFs "
    "(~3GB), and is used automatically when present."
    if _reader == "pdfplumber"
    else "docling is installed and used first; pdfplumber takes over if it fails."
)

st.sidebar.divider()
st.sidebar.markdown("**Data paths**")
st.sidebar.code(
    f"raw      {settings.raw_dir}\n"
    f"parsed   {settings.parsed_dir}\n"
    f"db       {settings.duckdb_path}\n"
    f"reports  {settings.reports_dir}",
    language="text",
)

st.sidebar.divider()
st.sidebar.caption(
    "Research tool only. Does not give buy/sell advice."
)


# ──────────────────────────────────────────────────────────────────────
# Page: Dashboard
# ──────────────────────────────────────────────────────────────────────
def page_dashboard() -> None:
    st.title("Dashboard")
    st.caption("A snapshot of what's been parsed, extracted and validated.")

    discovered = discover()
    parsed_jsons = (
        list(settings.parsed_dir.rglob("*.json")) if settings.parsed_dir.exists() else []
    )
    with connect() as con:
        n_figs = con.execute("SELECT COUNT(*) FROM figures").fetchone()[0]
        n_syms = con.execute("SELECT COUNT(DISTINCT symbol) FROM figures").fetchone()[0]
        n_quarters = con.execute(
            "SELECT COUNT(DISTINCT quarter) FROM figures"
        ).fetchone()[0]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("PDFs discovered", len(discovered))
    c2.metric("Parsed files", len(parsed_jsons))
    c3.metric("Figures stored", n_figs)
    c4.metric("Companies × quarters", f"{n_syms} × {n_quarters}")

    st.divider()

    # Files breakdown
    col_left, col_right = st.columns([1, 1])
    with col_left:
        st.subheader("Discovered PDFs")
        if not discovered:
            st.info(
                "No PDFs found under `data/raw/`. "
                "Add them in the **Upload** or **Actions** pages."
            )
        else:
            df = _discovered_frame(discovered)
            st.dataframe(df, use_container_width=True, hide_index=True)

            empty = df[(df["tables"] == 0)]
            if not empty.empty:
                names = ", ".join(empty["file"].tolist())
                st.warning(
                    f"**No tables found in: {names}**\n\n"
                    "Extraction only reads table chunks, so these yield nothing. "
                    "The usual cause is the wrong document — a *Notice of Board "
                    "Meeting* or *Outcome* letter rather than the results "
                    "statement itself. A real statement runs several pages of "
                    "numeric tables."
                )

    with col_right:
        st.subheader("Figures by company")
        with connect() as con:
            rows = con.execute(
                """
                SELECT symbol,
                       COUNT(DISTINCT quarter) AS quarters,
                       COUNT(*)               AS figures,
                       SUM(CASE WHEN status = 'unverified' THEN 1 ELSE 0 END) AS unverified
                  FROM figures
                 GROUP BY symbol
                 ORDER BY symbol
                """
            ).fetchall()
        if not rows:
            st.info("No figures yet. Run **Extract** in the Actions page.")
        else:
            df = pd.DataFrame(rows, columns=["symbol", "quarters", "figures", "unverified"])
            st.dataframe(df, use_container_width=True, hide_index=True)


# ──────────────────────────────────────────────────────────────────────
# Page: Companies
# ──────────────────────────────────────────────────────────────────────
def page_companies() -> None:
    st.title("Companies")

    syms = sorted(set(_list_symbols_from_raw()) | set(_list_symbols_from_db()))
    if not syms:
        st.info("No companies yet. Add files under `data/raw/<SYMBOL>/` first.")
        return

    sym = st.selectbox("Symbol", syms)
    if not sym:
        return

    df_all = _figures_df(symbol=sym)
    quarters = sorted(df_all["quarter"].unique()) if not df_all.empty else []

    tab_figures, tab_growth, tab_validation = st.tabs(
        ["Figures", "Growth (QoQ / YoY)", "Validation"]
    )

    with tab_figures:
        st.subheader(f"{sym} — extracted figures")
        if df_all.empty:
            st.info("No figures stored yet. Run **Extract** in the Actions page.")
        else:
            q = st.selectbox("Quarter", ["(all)"] + quarters, key="fig_q")
            df = df_all if q == "(all)" else df_all[df_all["quarter"] == q]
            df = df[["quarter", "name", "value", "basis", "page", "status", "source_text"]]
            st.dataframe(
                df.style.format({"value": lambda v: f"{v:,.2f}" if pd.notna(v) else "—"}),
                use_container_width=True,
                hide_index=True,
            )
            st.caption("Values in INR crore · EPS in INR per share")

            # verified vs unverified summary
            total = len(df_all)
            verified = int((df_all["status"] == "verified").sum())
            unverified = int((df_all["status"] == "unverified").sum())
            suspect = int((df_all["status"] == "suspect").sum())
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Total figures", total)
            c2.metric("Verified", verified)
            c3.metric("Suspect", suspect, delta_color="inverse")
            c4.metric("Unverified", unverified)
            if suspect:
                st.warning(
                    f"{suspect} figure(s) marked **suspect** — found on the "
                    "stated page but contradicting the filing's own arithmetic, "
                    "or carrying OCR-corrupted digits. Check these against the "
                    "PDF before relying on them."
                )

    with tab_growth:
        st.subheader(f"{sym} — QoQ / YoY growth")
        g = _growth_df(symbol=sym)
        if g.empty:
            st.info("No growth rows. Need at least two quarters of extracted figures.")
        else:
            g = g.copy()
            g["qoq"] = g["qoq"].map(lambda v: f"{v * 100:.2f}%" if pd.notna(v) else "—")
            g["yoy"] = g["yoy"].map(lambda v: f"{v * 100:.2f}%" if pd.notna(v) else "—")
            st.dataframe(g, use_container_width=True, hide_index=True)

    with tab_validation:
        st.subheader(f"{sym} — Screener validation")
        v = _validation_df(sym)
        if v.empty:
            st.info(
                "No validation report for this company. "
                "Add `data/raw/" + sym + "/" + sym + "_screener.xlsx` and run **Validate**."
            )
        else:
            matches = int((v["status"] == "match").sum())
            mismatches = int((v["status"] == "mismatch").sum())
            missing = int((v["status"] == "missing").sum())
            c1, c2, c3 = st.columns(3)
            c1.metric("Match", matches)
            c2.metric("Mismatch", mismatches, delta_color="inverse")
            c3.metric("Missing", missing)

            def _row_style(row: pd.Series) -> list[str]:
                if row["status"] == "mismatch":
                    return ["background-color: rgba(220,38,38,0.12)"] * len(row)
                if row["status"] == "match":
                    return ["background-color: rgba(22,163,74,0.08)"] * len(row)
                return [""] * len(row)

            st.dataframe(
                v.style.apply(_row_style, axis=1),
                use_container_width=True,
                hide_index=True,
            )


# ──────────────────────────────────────────────────────────────────────
# Page: Validation
# ──────────────────────────────────────────────────────────────────────
def page_validation() -> None:
    st.title("Validation")
    st.caption("Per-symbol report comparing extracted figures to Screener.in.")

    reports = (
        sorted(settings.reports_dir.glob("validation_*.csv"))
        if settings.reports_dir.exists()
        else []
    )
    if not reports:
        st.info(
            "No validation reports yet. Add Screener xlsx files and run **Validate** "
            "in the Actions page."
        )
        return

    # Aggregate summary
    total = 0
    matches = 0
    all_mismatches: list[dict] = []
    for path in reports:
        df = pd.read_csv(path)
        for _, r in df.iterrows():
            if r["status"] == "missing":
                continue
            total += 1
            if r["status"] == "match":
                matches += 1
            elif r["status"] == "mismatch":
                all_mismatches.append(r.to_dict())

    c1, c2, c3 = st.columns(3)
    c1.metric("Total compared", total)
    c2.metric("Match rate", f"{matches / total * 100:.1f}%" if total else "—")
    c3.metric("Mismatches", len(all_mismatches))

    st.divider()
    if all_mismatches:
        st.subheader("Mismatches across all companies")
        st.dataframe(pd.DataFrame(all_mismatches), use_container_width=True, hide_index=True)
    else:
        st.success("No mismatches.")

    st.divider()
    st.subheader("Reports")
    for path in reports:
        sym = path.stem.replace("validation_", "")
        with st.expander(sym):
            df = pd.read_csv(path)
            st.dataframe(df, use_container_width=True, hide_index=True)
            with path.open("rb") as f:
                st.download_button(
                    "Download CSV",
                    data=f.read(),
                    file_name=path.name,
                    mime="text/csv",
                    key=f"dl_{sym}",
                )


# ──────────────────────────────────────────────────────────────────────
# Page: Actions
# ──────────────────────────────────────────────────────────────────────
def page_actions() -> None:
    st.title("Actions")
    st.caption("Run the pipeline. Each button is equivalent to its CLI command.")

    syms = _list_symbols_from_raw()
    sym_opt = ["(all)"] + syms if syms else ["(none)"]
    col1, col2 = st.columns([2, 1])
    with col1:
        picked = st.selectbox("Scope", sym_opt)
    with col2:
        force = st.checkbox("Force re-parse", value=False)
    target: str | None = None if picked in ("(all)", "(none)") else picked

    st.divider()
    b1, b2, b3, b4 = st.columns(4)

    with b1:
        if st.button("Parse", use_container_width=True):
            with st.spinner(f"Reading PDFs with {_active_pdf_reader()}…"):
                r = parse_all(symbol=target, force=force)
            st.success(
                f"parse — found={r['found']} processed={r['processed']} "
                f"errors={len(r['errors'])}"
            )
            after = _discovered_frame(discover())
            got = after[after["tables"] != "—"]
            if not got.empty:
                total_tables = int(got["tables"].sum())
                st.caption(f"{total_tables} table(s) found across parsed files.")
                if total_tables == 0:
                    st.warning(
                        "No tables in any parsed file — extraction will find "
                        "nothing. Check you have the results statement, not a "
                        "covering letter."
                    )
            for err in r["errors"]:
                # A non-PDF has a known cause and a known fix, so say it rather
                # than printing it as raw output.
                if "is not a PDF" in err:
                    st.error(err)
                else:
                    st.code(err)

    with b2:
        if st.button("Extract", use_container_width=True):
            try:
                with st.spinner("Calling LLM for figure extraction…"):
                    r = extract_all(symbol=target)
                st.success(f"extract — processed={r['processed']} errors={len(r['errors'])}")
                if r["errors"]:
                    st.code("\n".join(r["errors"]))
            except RuntimeError as exc:
                st.error(f"{exc}\n\nSet LLM_PROVIDER / API key in .env, then restart Streamlit.")

    with b3:
        if st.button("Validate", use_container_width=True):
            with st.spinner("Comparing against Screener exports…"):
                r = validate_all(symbol=target)
            st.success(
                f"validate — compared={r['total_compared']} "
                f"match={r['match_pct']:.1f}% mismatches={len(r['mismatches'])}"
            )

    with b4:
        if st.button("Run all", type="primary", use_container_width=True):
            try:
                with st.spinner("Parsing…"):
                    p = parse_all(symbol=target, force=force)
                with st.spinner("Extracting…"):
                    e = extract_all(symbol=target)
                with st.spinner("Validating…"):
                    v = validate_all(symbol=target)
                st.success(
                    f"parse processed={p['processed']} · "
                    f"extract processed={e['processed']} · "
                    f"validate compared={v['total_compared']} match={v['match_pct']:.1f}%"
                )
            except RuntimeError as exc:
                st.error(str(exc))

    st.divider()
    st.subheader("Discovered files")
    discovered = discover()
    if discovered:
        df = pd.DataFrame(
            [
                {
                    "symbol": d.symbol,
                    "quarter": d.quarter,
                    "type": d.doc_type,
                    "file": d.path.name,
                }
                for d in discovered
            ]
        )
        st.dataframe(df, use_container_width=True, hide_index=True)
    else:
        st.info("No PDFs discovered under `data/raw/`.")


# ──────────────────────────────────────────────────────────────────────
# Page: Upload
# ──────────────────────────────────────────────────────────────────────
def page_upload() -> None:
    st.title("Upload")
    st.caption(
        "Drop a results PDF, transcript PDF or Screener xlsx. "
        "File names must follow the convention:"
    )
    st.code(
        "<SYMBOL>_<QUARTER>_results.pdf        e.g. INFY_Q2FY27_results.pdf\n"
        "<SYMBOL>_<QUARTER>_transcript.pdf     e.g. INFY_Q2FY27_transcript.pdf\n"
        "<SYMBOL>_screener.xlsx                e.g. INFY_screener.xlsx",
        language="text",
    )

    uploaded = st.file_uploader(
        "Choose one or more files",
        type=["pdf", "xlsx"],
        accept_multiple_files=True,
    )
    if not uploaded:
        return

    saved: list[str] = []
    rejected: list[str] = []
    for f in uploaded:
        name = f.name
        sym = _symbol_from_filename(name)
        if sym is None:
            rejected.append(f"{name} — unrecognised name")
            continue
        dest_dir = settings.raw_dir / sym
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / name
        dest.write_bytes(f.getbuffer())
        saved.append(str(dest))

    if saved:
        st.success(f"Saved {len(saved)} file(s):")
        for p in saved:
            st.caption(p)
    if rejected:
        st.error("Rejected:")
        for r in rejected:
            st.caption(r)


def _symbol_from_filename(name: str) -> str | None:
    """Pull SYMBOL out of either the results/transcript or Screener name."""
    m = FILE_RE.match(name)
    if m:
        return m.group("symbol").upper()
    if name.lower().endswith("_screener.xlsx"):
        return name.split("_")[0].upper()
    return None


# ──────────────────────────────────────────────────────────────────────
# Router
# ──────────────────────────────────────────────────────────────────────
if page == "Dashboard":
    page_dashboard()
elif page == "Companies":
    page_companies()
elif page == "Validation":
    page_validation()
elif page == "Actions":
    page_actions()
elif page == "Upload":
    page_upload()
