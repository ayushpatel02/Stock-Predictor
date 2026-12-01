# Indian Stock Research Assistant

Stage 1 of a research tool that reads Indian listed companies' quarterly results
and earnings call transcripts (PDFs), extracts financial figures, validates them
against Screener.in exports, and computes basic ratios.

This stage is parsing + extraction + validation + ratios + CLI. Later stages
add search, cited Q&A, a web UI and an API.

**This is a research tool. It must never give buy/sell advice.**

---

## Quickstart

```bash
# 1. Python 3.11+ virtual env
python -m venv venv
source venv/bin/activate          # on Windows: venv\Scripts\activate
pip install -r requirements.txt

# 2. Configuration
cp .env.example .env
# edit .env — set LLM_PROVIDER, LLM_MODEL and the matching API key

# 3. Put your downloads in data/raw/<SYMBOL>/ (see "Data layout" below)
#    (or upload them from the Streamlit UI — see next section)

# 4a. Run from the CLI
python -m src.cli run-all --symbol INFY

# 4b. …or run the UI and click the Actions page
streamlit run app/streamlit_app.py
```

### The Streamlit UI

```bash
streamlit run app/streamlit_app.py
# then open http://localhost:8501
```

The UI has five pages:

| Page | What it does |
|---|---|
| **Dashboard** | Counts of PDFs discovered / parsed / figures stored / symbols × quarters, plus a per-company summary |
| **Companies** | Pick a symbol: see extracted figures (with page + source text), QoQ/YoY growth, and the Screener validation report with mismatches highlighted |
| **Validation** | Aggregate match rate across all companies, every mismatch in one table, CSV downloads |
| **Actions** | Buttons to run `parse`, `extract`, `validate` or the full pipeline, scoped to one symbol or all |
| **Upload** | Drop PDFs or Screener xlsx files; they're routed to `data/raw/<SYMBOL>/` by filename |

The UI calls the same functions as the CLI — nothing is duplicated.

---

## Data layout

Place files under `data/` using these exact names:

```
data/raw/<SYMBOL>/<SYMBOL>_<QUARTER>_results.pdf
data/raw/<SYMBOL>/<SYMBOL>_<QUARTER>_transcript.pdf
data/raw/<SYMBOL>/<SYMBOL>_screener.xlsx
```

- `<SYMBOL>` — the NSE ticker, uppercase. Examples: `INFY`, `LT`, `ITC`, `LTF`,
  `BEL`, `COALINDIA`, `INDHOTEL`, `LAURUSLABS`, `VEDL`, `PRICOLLTD`.
- `<QUARTER>` — Indian-financial-year format `Q<n>FY<yy>`, where FY runs
  April to March. So `Q2FY27` means Jul–Sep 2026.
- Missing files are fine: they are logged and skipped, not fatal.

---

## CLI

Every command accepts `--symbol <SYMBOL>` to filter.

```bash
# Discover PDFs, read each one, write page-anchored chunks to data/parsed/
python -m src.cli parse   [--symbol INFY] [--force]

# Send result-PDF table chunks to the LLM, store figures in DuckDB
python -m src.cli extract [--symbol INFY]

# Compare extracted figures against Screener exports; write CSV reports
python -m src.cli validate [--symbol INFY]

# Compute QoQ and YoY growth for revenue and PAT from stored figures
python -m src.cli ratios  [--symbol INFY]

# parse + extract + validate + ratios
python -m src.cli run-all [--symbol INFY] [--force]
```

Every command prints a short summary (files processed, skipped, errors).

---

## What each stage does

| Stage | Module | Output |
|---|---|---|
| Parse | `src/ingest.py` | `data/parsed/<SYMBOL>/<file>.json` — list of page-anchored chunks (`text` or `table` in Markdown) |

### Which PDF reader runs

`pdfplumber` is the baseline and is installed by `requirements.txt`. It is pure
Python — no system binaries, no ML model — so parsing is deterministic and
always available.

`docling` is an optional upgrade with better layout detection on awkward PDFs,
but it pulls `torch` (~3 GB):

```bash
pip install docling
```

When docling is installed it is used first; if it is absent, or its model fails
on a given document, pdfplumber takes over and parsing continues. The parse log
names which reader ran and how many tables it found.
| Extract | `src/extract.py` | DuckDB table `figures` — one row per (symbol, quarter, figure) with value in INR crore, page, source text and status |
| Validate | `src/validate.py` | `data/reports/validation_<SYMBOL>.csv` — per-row match/mismatch/missing vs Screener |
| Ratios | `src/ratios.py` | In-memory table of QoQ/YoY growth for revenue and PAT |

Figures extracted from each results PDF (consolidated basis first, standalone
only if the consolidated column is missing):

- `revenue_from_operations`
- `total_income`
- `ebitda` (only if stated)
- `profit_before_tax`
- `profit_after_tax`
- `basic_eps`
- `diluted_eps`

Units are converted to **INR crore** on write. EPS stays in **INR per share**.
The original unit is recorded in `unit_as_reported` so the conversion is
auditable.

---

## Reading the validation report

`data/reports/validation_<SYMBOL>.csv` has one row per (quarter, metric):

| Column | Meaning |
|---|---|
| `extracted` | our value, in INR crore (or INR for EPS) |
| `screener` | Screener's value for the same cell |
| `diff_pct` | abs(extracted − screener) / abs(screener) |
| `status` | `match` if diff ≤ 1%, `mismatch` if diff > 1%, `missing` otherwise |
| `page` | the source page number in the PDF |

To triage mismatches, open the PDF at the listed page and check whether the
number is on the consolidated or standalone side, whether we picked the right
row, and whether the unit text matches.

---

## Engineering notes

- `src/llm.py` is the **only** module that talks to an LLM SDK. Everything else
  calls `complete_json(prompt, schema)`.
- LLM responses are cached on disk under `data/llm_cache/` keyed by the prompt
  + schema hash, so reruns cost nothing.
- Tests never call a real LLM — they `monkeypatch src.llm.complete_json` with a
  fake.
- Code in `src/` uses `logging`, not `print`. The CLI is the only place that
  writes to stdout.

---

## Running tests

```bash
pytest
```

Tests use synthetic one-page PDFs and tiny Screener-style Excel files generated
inside the test; no real company data is in the repo.

---

## Scope boundaries

In this stage, the tool does **not** do:

- vector search over documents
- question answering
- agents / chains / web scraping
- web UI, API or Docker

Those come in stages 2 and 3.

---

## Not investment advice

This is a research tool. It extracts and validates figures and reports them
back. It does not give buy / hold / sell recommendations and must not be used
as a substitute for professional investment advice.
