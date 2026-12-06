# WeighToGo analytics dashboard

The read-only Streamlit dashboard focuses on case totals for the three
nutritional indicators: weight-for-age (WFA), height-for-age (HFA), and
weight-for-length/height (WFL/H). Calendar year, period, and barangay filters
drive the KPI cards and full-width nutritional-status donut. A three-option
filter inside the status container selects WFA, HFA, or WFL/H. Its donut is
positioned beside a status legend with exact counts and percentages, also
available in hover tooltips. The `Include Normal` checkbox adds or removes
normal cases and recalculates the total and shares. Calendar year, period, and
barangay apply to this chart as well.
January through March are consolidated as `Jan - Mar / Q1`; April through
December are selectable as individual months. A refresh control reruns the
read-only queries.

The KPI row shows assessed children, cases per indicator, and supplement doses
given for the selected period and barangay. A separate demographics section
counts each child once using their most recent assessment in the period, then
shows gender and age-bracket distributions as donut charts beside formal
legends with category counts and percentage shares. Hovering over a slice also
shows its exact count and share. A `60+ months` group appears when applicable.

The dashboard also includes a three-chart, year-round issue-status trend
section for WFA, HFA, and WFL/H. It follows the selected calendar year and
barangay, combines January through March into `Jan - Mar`, and omits `Normal`
status. The period selector does not truncate these annual trends.

Counts are summed from `etl.fact_health_trends`. Each indicator is an
independent measure, so the combined total represents indicator cases and
should not be interpreted as unique children. The dashboard does not show
assessment-level records or unrelated ETL summaries.

The dashboard uses the same `SUPABASE_DB_URL` or `DATABASE_URL` configuration
as the loader, including the project-root `.env` file. It does not write to the
database.

## Run

From the repository root, install the project dependencies and start Streamlit:

```powershell
python -m pip install -r requirements.txt
python -m streamlit run dashboard.py
```

The database must have the tables from
[`pipelines/transformation/transformation_schema.sql`](../pipelines/transformation/transformation_schema.sql)
and contain data loaded by the ETL. The configured database role needs `SELECT`
access to the dashboard's `etl` tables. If the connection or query fails, the
dashboard reports the issue rather than substituting demo CSVs.
