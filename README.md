# WeighToGo ETL Pipeline

WeighToGo is an end-to-end ETL pipeline for monthly child nutrition data. It
extracts records from Supabase, transforms them into dimension and fact data,
loads them transactionally into a PostgreSQL `etl` schema, and presents
municipal nutrition indicators through a read-only Streamlit dashboard.

## Pipeline overview

```text
Supabase source
  tbl_children + tbl_assessments + tbl_supplements
                    |
                    v
Stage 1: Extraction
  Paginated REST requests, monthly window, source validation
                    |
                    v
Stage 2: Transformation
  Cleaning, standardization, quarantine, dimensions, facts, trends
                    |
                    v
Stage 3: Data Load
  Transactional dimension/fact replacement and load ledger
                    |
                    v
PostgreSQL etl schema
                    |
                    v
Streamlit business dashboard
```

## Features

- Monthly, half-open date window: `[YYYY-MM-01, next-month-01)`
- Paginated Supabase extraction
- Age, child, assessment, and supplement validation
- Transformation quarantine for rejected records
- Transactional PostgreSQL loading
- Dimensions before facts
- Window-scoped rerun replacement with no duplicate fact rows
- Audit lineage through run, batch, parent-extraction, and load IDs
- Durable `etl.load_runs` ledger
- WFA, HFA, WFL/H dashboard totals and demographic breakdowns
- Synthetic demo for transformation and validation scenarios

## Requirements

- Windows PowerShell
- Python 3.13 or compatible supported Python version
- Supabase project with:
  - `tbl_children`
  - `tbl_assessments`
  - `tbl_supplements`
- Supabase-hosted or externally accessible PostgreSQL target
- Network access to Supabase

Python packages are listed in `requirements.txt`.

## Project structure

```text
.github/workflows/      Scheduled and manual pipeline execution
data/                   Ignored runtime extracts, transformed handoffs, and demos
demo/fixtures/          Synthetic demonstration inputs
docs/
  extraction/           Stage 1 documentation
  transformation/       Stage 2 documentation
  load/                 Stage 3 data-load documentation
  dashboard.md          Dashboard behavior and database requirements
extraction/             Compatibility extraction module
pipelines/
  extraction/           Extraction implementation
  transformation/      Transformation implementation and target SQL contract
  loading/             Transactional PostgreSQL loader and loader tests
scripts/                CLI pipeline, rerun, deletion, and demo utilities
dashboard.py            Streamlit dashboard
test_dashboard.py       Dashboard unit tests
```

## Configuration

Copy the example environment file:

```powershell
Copy-Item .env.example .env
```

Configure these values:

```dotenv
SUPABASE_URL=https://project.supabase.co
SUPABASE_ANON_KEY=replace-with-anon-key
SUPABASE_DB_URL=postgresql://pipeline_user:replace-password@host:5432/postgres
WEIGHTOGO_LOAD_LOG=logs/load-runs.jsonl
WEIGHTOGO_CODE_VERSION=local
```

The `.env` file and database credentials are ignored by Git. Never commit a
real anon key, database password, service key, raw health export, or database
dump.

## Installation

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

## Target database setup

Apply the target contract once, or whenever the SQL contract is intentionally
updated:

```powershell
psql "$env:SUPABASE_DB_URL" -f pipelines/transformation/transformation_schema.sql
```

The target `etl` schema contains:

| Table | Type | Purpose |
|---|---|---|
| `transformation_runs` | Audit/run control | Transformation attempt lineage |
| `dim_child` | Dimension | Batch-scoped child attributes |
| `fact_assessment` | Fact | Anthropometric assessment records |
| `fact_supplement` | Fact | Vitamin and deworming administrations |
| `fact_health_trends` | Aggregate fact | Barangay/month/indicator/status counts |
| `transformation_profiles` | Quality audit | Profiling issues from transformation |
| `transformation_quarantine` | Restricted audit | Rejected source records and reasons |
| `load_runs` | Load audit | Durable load status, counts, timestamps, and code version |

See `pipelines/transformation/transformation_schema.sql` for keys,
constraints, foreign keys, and indexes.

## Run extraction and transformation

Run a monthly pipeline batch without loading:

```powershell
python scripts/run_pipeline.py --period 2026-10
```

This extracts, validates, transforms, and writes the Stage 2 handoff under:

```text
data/transformed/2026-10/<run_id>/
```

The handoff includes dimension/fact CSV files, profile and quarantine audits,
validation results, and `run_summary.csv`.

## Run the complete pipeline

```powershell
python scripts/run_pipeline.py --period 2026-10 --load
```

An approved transformation loads operational and audit rows through one
PostgreSQL transaction. A manual-review or rejected transformation writes
available audit metadata but does not replace operational facts.

Load an existing Stage 2 handoff:

```powershell
python -m scripts.load_handoff --period 2026-10
python -m scripts.load_handoff --directory data/transformed/2026-10/<run_id>
```

## Rerunning a month

A rerun is idempotent for its window:

1. The loader deletes prior dimension/fact rows for every batch in the same
   half-open window.
2. It inserts the complete approved current handoff.
3. It replaces audit detail only for the current run ID.
4. It runs post-load reconciliation.
5. It commits only when critical checks pass.

Preview month deletion without changing the database:

```powershell
python -m scripts.delete_month_records --period 2026-10
```

Delete a month:

```powershell
python -m scripts.delete_month_records --period 2026-10 --execute
```

By default, run and quarantine audit history is retained. Deleting audit rows
is explicit and irreversible:

```powershell
python -m scripts.delete_month_records --period 2026-10 --execute --include-audit
```

## Scheduled execution

`.github/workflows/etl.yml` schedules the pipeline monthly at
**02:00 Asia/Manila**. GitHub Actions runs in UTC; the schedule is
`0 18 4 * *`, which corresponds to 02:00 Manila time on the 5th.

The scheduled run automatically selects the immediately previous month.
Manual runs can select a month through `workflow_dispatch`.

Configure these GitHub Actions secrets:

- `SUPABASE_URL`
- `SUPABASE_ANON_KEY`
- `SUPABASE_DB_URL`

The workflow uploads transformed handoffs and load logs as protected workflow
artifacts.

## Run the dashboard

```powershell
python -m streamlit run dashboard.py
```

The dashboard is read-only and requires `SELECT` access to the `etl` tables.
It does not fall back to demo CSV data when the database query fails.

Dashboard documentation: `docs/dashboard.md`

## Run the synthetic demo

```powershell
python scripts/run_demo.py
```

The demo uses only synthetic fixture CSVs. It creates clean and eight
validation scenarios under `data/demo-output/` and does not access Supabase or
PostgreSQL.

Demo guide: `docs/demo-walkthrough.md`

## Validation

Run the complete test suite:

```powershell
python -m unittest discover -v
```

Run focused suites:

```powershell
python -m unittest pipelines.loading.test_loader -v
python -m unittest pipelines.transformation.test_health_trends -v
python -m unittest pipelines.extractions.test_extractor -v
python -m unittest test_dashboard.py -v
```

Stage 3 additionally performs live reconciliation for:

- Received, inserted, rejected, and target row counts
- Primary-key and source-key uniqueness
- Assessment and supplement foreign keys
- Assessment-to-three-indicator health-trend reconciliation
- Batch and run identity
- Transaction commit or rollback

## Documentation

- Extraction: `docs/extraction/lab3.md`
- Transformation: `docs/transformation/lab4.md`
- Health-trend rules: `docs/transformation/health-trends.md`
- Stage 3 loading: `docs/load/lab5.md`
- Dashboard: `docs/dashboard.md`
- Demonstration: `docs/demo-walkthrough.md`
- GitHub issue index: `docs/github-issues.md`

## Security and repository hygiene

- `.env` and credentials are ignored.
- `data/`, `logs/`, caches, databases, and local virtual environments are ignored.
- The loader redacts credentials and sensitive payloads from load logs.
- Quarantine data requires restricted database access.
- Use least-privilege database roles for extraction and loading.
- Do not upload raw health exports or database dumps to GitHub or workflow
  artifacts.
