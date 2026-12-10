"""Read-only Streamlit dashboard for the loaded ETL analytics tables."""

from datetime import datetime
from html import escape
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from psycopg.rows import dict_row

from pipelines.loading.loader import LoadValidationError, create_psycopg_connection


def _query_all(
    connection: Any,
    query: str,
    parameters: Sequence[Any] = (),
) -> List[Dict[str, Any]]:
    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query, parameters)
        return cursor.fetchall()


def _query_one(
    connection: Any,
    query: str,
    parameters: Sequence[Any] = (),
) -> Dict[str, Any]:
    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query, parameters)
        row = cursor.fetchone()
        if row is None:
            raise RuntimeError("The dashboard query returned no row.")
        return row


def fetch_options(connection: Any, query: str) -> List[Any]:
    return [row["value"] for row in _query_all(connection, query)]


def fetch_yearly_issue_trends(
    connection: Any,
    year: str,
    barangay: Optional[str],
) -> List[Dict[str, Any]]:
    filters = [
        "assessment_month >= %s",
        "assessment_month < %s",
        "UPPER(TRIM(nutritional_status)) <> 'NORMAL'",
    ]
    parameters: List[Any] = [f"{year}-01", f"{int(year) + 1}-01"]
    if barangay is not None:
        filters.append("barangay_name = %s")
        parameters.append(barangay)

    return _query_all(
        connection,
        f"""
        SELECT indicator, assessment_month, nutritional_status,
               SUM(total_count) AS total_count
        FROM etl.fact_health_trends
        WHERE {" AND ".join(filters)}
        GROUP BY indicator, assessment_month, nutritional_status
        ORDER BY indicator, assessment_month, nutritional_status
        """,
        parameters,
    )


def _dashboard_period_bounds(year: str, period: str) -> Tuple[str, str]:
    period_months = {
        "Jan - Mar / Q1": (1, 4),
        "Apr": (4, 5),
        "May": (5, 6),
        "Jun": (6, 7),
        "Jul": (7, 8),
        "Aug": (8, 9),
        "Sep": (9, 10),
        "Oct": (10, 11),
        "Nov": (11, 12),
        "Dec": (12, 13),
    }
    if period not in period_months:
        raise ValueError("Choose a supported dashboard period.")

    start_month, end_month = period_months[period]
    start = f"{year}-{start_month:02d}"
    if end_month == 13:
        end = f"{int(year) + 1}-01"
    else:
        end = f"{year}-{end_month:02d}"
    return start, end


def fetch_period_population_summary(
    connection: Any,
    year: str,
    period: str,
    barangay: Optional[str] = None,
) -> Dict[str, Any]:
    start, end = _dashboard_period_bounds(year, period)
    filters = ["fa.assessment_month >= %s", "fa.assessment_month < %s"]
    parameters: List[Any] = [start, end]
    if barangay is not None:
        filters.append("dc.barangay_name = %s")
        parameters.append(barangay)

    return _query_one(
        connection,
        f"""
        WITH filtered_assessments AS (
            SELECT dc.source_child_id, dc.gender, fa.age_months,
                   fa.date_measured, fa.batch_id, fa.assessment_id
            FROM etl.fact_assessment AS fa
            JOIN etl.dim_child AS dc
              ON dc.batch_id = fa.batch_id
             AND dc.child_key = fa.child_key
            WHERE {" AND ".join(filters)}
        ),
        latest_assessments AS (
            SELECT DISTINCT ON (source_child_id)
                   source_child_id, gender, age_months
            FROM filtered_assessments
            ORDER BY source_child_id, date_measured DESC,
                     batch_id DESC, assessment_id DESC
        )
        SELECT
            COUNT(*) AS assessed_children,
            COUNT(*) FILTER (WHERE gender = 'FEMALE') AS girls,
            COUNT(*) FILTER (WHERE gender = 'MALE') AS boys,
            COUNT(*) FILTER (WHERE gender = 'UNKNOWN') AS unknown_gender,
            COUNT(*) FILTER (WHERE age_months BETWEEN 0 AND 11) AS age_0_11,
            COUNT(*) FILTER (WHERE age_months BETWEEN 12 AND 23) AS age_12_23,
            COUNT(*) FILTER (WHERE age_months BETWEEN 24 AND 35) AS age_24_35,
            COUNT(*) FILTER (WHERE age_months BETWEEN 36 AND 47) AS age_36_47,
            COUNT(*) FILTER (WHERE age_months BETWEEN 48 AND 59) AS age_48_59,
            COUNT(*) FILTER (WHERE age_months >= 60) AS age_60_plus
        FROM latest_assessments
        """,
        parameters,
    )


def fetch_period_supplement_dose_count(
    connection: Any,
    year: str,
    period: str,
    barangay: Optional[str] = None,
) -> int:
    start, end = _dashboard_period_bounds(year, period)
    filters = ["fs.supplement_month >= %s", "fs.supplement_month < %s"]
    parameters: List[Any] = [start, end]
    if barangay is not None:
        filters.append("dc.barangay_name = %s")
        parameters.append(barangay)

    row = _query_one(
        connection,
        f"""
        SELECT COUNT(*) AS total_doses
        FROM etl.fact_supplement AS fs
        JOIN etl.dim_child AS dc
          ON dc.batch_id = fs.batch_id
         AND dc.child_key = fs.child_key
        WHERE {" AND ".join(filters)}
        """,
        parameters,
    )
    return row["total_doses"]


def fetch_indicator_period_counts(
    connection: Any,
    year: str,
    period: str,
    barangay: Optional[str] = None,
) -> List[Dict[str, Any]]:
    start, end = _dashboard_period_bounds(year, period)
    filters = ["assessment_month >= %s", "assessment_month < %s"]
    parameters: List[Any] = [start, end]
    if barangay is not None:
        filters.append("barangay_name = %s")
        parameters.append(barangay)
    return _query_all(
        connection,
        f"""
        SELECT indicator, SUM(total_count) AS total_cases
        FROM etl.fact_health_trends
        WHERE {" AND ".join(filters)}
        GROUP BY indicator
        ORDER BY indicator
        """,
        parameters,
    )


def fetch_nutritional_status_counts(
    connection: Any,
    year: str,
    period: str,
    indicator: str,
    barangay: Optional[str] = None,
) -> List[Dict[str, Any]]:
    start, end = _dashboard_period_bounds(year, period)
    filters = [
        "assessment_month >= %s",
        "assessment_month < %s",
        "indicator = %s",
    ]
    parameters: List[Any] = [start, end, indicator]
    if barangay is not None:
        filters.append("barangay_name = %s")
        parameters.append(barangay)
    return _query_all(
        connection,
        f"""
        SELECT nutritional_status, SUM(total_count) AS total_cases
        FROM etl.fact_health_trends
        WHERE {" AND ".join(filters)}
        GROUP BY nutritional_status
        ORDER BY total_cases DESC, nutritional_status
        """,
        parameters,
    )


def build_nutritional_status_breakdown(
    status_rows: Sequence[Mapping[str, Any]],
    include_normal: bool,
) -> Tuple[List[Dict[str, Any]], int]:
    breakdown = []
    for row in status_rows:
        status = str(row["nutritional_status"]).strip()
        if not include_normal and status.upper() == "NORMAL":
            continue
        breakdown.append({
            "Status": status.replace("_", " ").title(),
            "Cases": int(row["total_cases"]),
        })

    total_cases = sum(row["Cases"] for row in breakdown)
    if total_cases:
        for row in breakdown:
            percentage = row["Cases"] / total_cases * 100
            row["Share"] = (
                f"{percentage:.2f}%"
                if percentage < 0.1
                else f"{percentage:.1f}%"
            )
    return breakdown, total_cases


def build_indicator_issue_trend_data(
    trend_rows: Sequence[Mapping[str, Any]],
    indicator: str,
    year: str,
) -> Any:
    import pandas as pd

    period_order = ["Jan - Mar"] + [
        datetime(year=int(year), month=month, day=1).strftime("%b")
        for month in range(4, 13)
    ]
    selected_rows = []
    for row in trend_rows:
        status = str(row["nutritional_status"]).strip()
        month = str(row["assessment_month"])
        if (
            row["indicator"] != indicator
            or status.upper() == "NORMAL"
            or month[:4] != year
        ):
            continue
        period = (
            "Jan - Mar"
            if month[-2:] in ("01", "02", "03")
            else datetime.strptime(month, "%Y-%m").strftime("%b")
        )
        selected_rows.append({
            "Period": period,
            "Status": status.replace("_", " ").title(),
            "Cases": int(row["total_count"]),
        })

    if not selected_rows:
        return pd.DataFrame(columns=["Period", "Status", "Cases"])

    source = pd.DataFrame(selected_rows)
    statuses = sorted(source["Status"].unique())
    counts = source.groupby(["Period", "Status"])["Cases"].sum()
    full_index = pd.MultiIndex.from_product(
        [period_order, statuses],
        names=["Period", "Status"],
    )
    return (
        counts.reindex(full_index, fill_value=0)
        .rename("Cases")
        .reset_index()
    )


def build_demographic_breakdowns(
    population_summary: Mapping[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    assessed_children = int(population_summary["assessed_children"])
    gender_fields = [
        ("Girls", "girls"),
        ("Boys", "boys"),
        ("Unknown gender", "unknown_gender"),
    ]
    age_fields = [
        ("0-11 months", "age_0_11"),
        ("12-23 months", "age_12_23"),
        ("24-35 months", "age_24_35"),
        ("36-47 months", "age_36_47"),
        ("48-59 months", "age_48_59"),
        ("60+ months", "age_60_plus"),
    ]

    def build_rows(fields: Sequence[Tuple[str, str]]) -> List[Dict[str, Any]]:
        rows = []
        for label, key in fields:
            count = int(population_summary[key])
            if label == "60+ months" and count == 0:
                continue
            share = count / assessed_children if assessed_children else 0
            rows.append(
                {
                    "Category": label,
                    "Children": count,
                    "Share": f"{share:.1%}",
                }
            )
        return rows

    return build_rows(gender_fields), build_rows(age_fields)


def main() -> None:
    import altair as alt
    import pandas as pd
    import psycopg
    import streamlit as st

    st.set_page_config(page_title="WeighToGo", page_icon="W", layout="wide", initial_sidebar_state="collapsed")
    st.markdown(
        """
        <style>
        :root { --ink:#1E3F2F; --body:#2D3B34; --muted:#64746C; --canvas:#F4F6F5; --line:#DCE5E0; --pine:#3A6F56; --forest:#28543F; --mint:#EBF2EE; }
        [data-testid="stAppViewContainer"] { background:var(--canvas); color:var(--body); height:100vh; overflow:hidden; }
        [data-testid="stToolbar"], [data-testid="stDecoration"], .stDeployButton,
        header[data-testid="stHeader"] { display:none !important; }
        [data-testid="stSidebar"], [data-testid="collapsedControl"] { display:none; }
        .block-container { max-width:100% !important; padding:.45rem 1.25rem .35rem !important; }
        [data-testid="stVerticalBlock"] { gap:.35rem !important; }
        [data-testid="stVerticalBlockBorderWrapper"] { background:#FFFFFF; border:1px solid #DCE5E0; border-radius:9px; padding:.65rem .85rem !important; box-shadow:0 2px 8px rgba(40,84,63,.045); }
        [data-testid="stMetric"] {height:auto; min-height:46px; box-sizing:border-box; padding:5px 8px; background:linear-gradient(0deg,#F0F5F2 0%,#FFFFFF 42%); border:1px solid #DCE5E0; border-radius:9px; box-shadow:inset 0 -2px 0 #8CB8A0,0 2px 8px rgba(40,84,63,.06); transition:box-shadow .18s ease, transform .18s ease}
        [data-testid="stMetric"]:hover {box-shadow:inset 0 -2px 0 #3A6F56,0 4px 12px rgba(40,84,63,.12); transform:translateY(-1px)}
        [data-testid="stMetricLabel"] p {font-size:10px; line-height:12px; white-space:nowrap; color:#64746C}
        [data-testid="stMetricValue"] {font-size:16px; line-height:1.2; color:#28543F; font-weight:700; overflow:visible}
        [data-testid="stElementToolbar"] {display:none}
        [data-testid="stCaptionContainer"] {color:#64746C}
        .top-banner {height:60px; margin-bottom:20px; box-sizing:border-box; display:flex; align-items:center; justify-content:space-between; padding:4px 4px 10px; border-radius:0; color:#1E3F2F; background:transparent; border-bottom:1px solid #DCE5E0}
        .banner-title {display:flex; flex-direction:column; gap:2px}
        .banner-eyebrow {font-size:9px; letter-spacing:1.35px; font-weight:700; color:#64746C}
        .banner-main {font-size:18px; font-weight:700; letter-spacing:-.25px; color:#1E3F2F}
        .banner-pill {font-size:10px; font-weight:600; color:#28543F; padding:5px 10px; border:1px solid #DCE5E0; border-radius:20px; background:#EBF2EE}
        .card-title {font-size:14px; font-weight:700; color:#1E3F2F; margin:0 0 2px}
        .status-card-title {font-size:12.5px; letter-spacing:-.35px; white-space:nowrap}
        [data-testid="stCheckbox"] label {white-space:nowrap; font-size:12px}
        [data-testid="stHorizontalBlock"]:has(.middle-card-marker) {align-items:stretch !important; margin-bottom:8px}
        [data-testid="stHorizontalBlock"]:has(.middle-card-marker) > [data-testid="column"] {height:245px !important; min-height:245px !important; align-self:stretch !important; display:flex; flex-direction:column}
        [data-testid="stHorizontalBlock"]:has(.middle-card-marker) > [data-testid="column"] > div {height:100%; flex:1; display:flex; flex-direction:column}
        [data-testid="stHorizontalBlock"]:has(.middle-card-marker) > [data-testid="column"] [data-testid="stVerticalBlockBorderWrapper"] {height:245px !important; min-height:245px !important; max-height:245px !important; flex:1 0 245px; box-sizing:border-box; display:flex; flex-direction:column}
        [data-testid="stHorizontalBlock"]:has(.middle-card-marker) > [data-testid="column"] [data-testid="stVerticalBlockBorderWrapper"] > [data-testid="stVerticalBlock"] {flex:1; min-height:0}
        [data-testid="stVerticalBlockBorderWrapper"]:has(.middle-card-marker) {height:245px !important; min-height:245px !important; max-height:245px !important; flex:1 0 245px; box-sizing:border-box; overflow:hidden; display:flex; flex-direction:column}
        .st-key-gender-distribution-card, .st-key-age-distribution-card, .st-key-status-distribution-card {height:245px !important; min-height:245px !important; max-height:245px !important; box-sizing:border-box; display:flex; flex-direction:column}
        .st-key-gender-distribution-card [data-testid="stVerticalBlockBorderWrapper"],
        .st-key-age-distribution-card [data-testid="stVerticalBlockBorderWrapper"],
        .st-key-status-distribution-card [data-testid="stVerticalBlockBorderWrapper"],
        .st-key-gender-distribution-card[data-testid="stVerticalBlockBorderWrapper"],
        .st-key-age-distribution-card[data-testid="stVerticalBlockBorderWrapper"],
        .st-key-status-distribution-card[data-testid="stVerticalBlockBorderWrapper"] {height:245px !important; min-height:245px !important; max-height:245px !important; flex:1 0 245px; box-sizing:border-box}
        [data-testid="stVerticalBlockBorderWrapper"]:has(.middle-card-marker) > [data-testid="stVerticalBlock"] {flex:1; align-items:stretch; justify-content:space-between}
        .middle-card-heading {height:38px; min-height:38px; max-height:38px; margin-bottom:6px; box-sizing:border-box; display:flex; flex-direction:column; justify-content:flex-start}
        .middle-card-heading.with-controls {height:38px; min-height:38px; max-height:38px}
        .status-card-heading {font-size:13px; line-height:1.2; white-space:nowrap; color:#1E3F2F; font-weight:700}
        [data-testid="stVerticalBlockBorderWrapper"]:has(.status-card-heading) [data-testid="stHorizontalBlock"]:has(.status-card-heading) {height:38px; min-height:38px; max-height:38px; margin-bottom:6px; align-items:flex-start !important}
        [data-testid="stVerticalBlockBorderWrapper"]:has(.status-card-heading) [data-baseweb="select"],
        [data-testid="stVerticalBlockBorderWrapper"]:has(.status-card-heading) [data-baseweb="select"] > div {min-height:24px !important; height:24px !important; padding:0 4px !important; font-size:11px !important}
        [data-testid="stVerticalBlockBorderWrapper"]:has(.status-card-heading) [data-baseweb="select"] {min-width:54px !important}
        [data-testid="stVerticalBlockBorderWrapper"]:has(.status-card-heading) [data-baseweb="select"] > div {padding-top:0 !important; padding-bottom:0 !important}
        [data-testid="stVerticalBlockBorderWrapper"]:has(.status-card-heading) [data-testid="stCheckbox"] label p {font-size:10.5px !important; white-space:nowrap !important}
        [data-testid="stVerticalBlockBorderWrapper"]:has(.status-card-heading) [data-testid="stCheckbox"] span[role="checkbox"] {width:13px !important; height:13px !important}
        .middle-card-heading .card-title {font-size:13px; line-height:1.2}
        .middle-card-heading .card-subtitle {font-size:11px; line-height:1.2; color:#64746C}
        .trend-title-line {display:flex; flex-direction:column; align-items:flex-start; gap:2px; white-space:nowrap; margin-bottom:10px}
        .small-table {font-size:11px; white-space:nowrap; width:100%; border-collapse:collapse}
        .small-table td,.small-table th {padding:4px 5px; text-align:left; white-space:nowrap; color:#2D3B34; border:0; border-bottom:1px solid #E6ECE8}
        .small-table th {background:#F3F7F5; color:#4A5D54; font-size:10.5px; font-weight:700; text-transform:uppercase}
        .small-table td:nth-child(n+2), .small-table th:nth-child(n+2) {text-align:right; font-variant-numeric:tabular-nums}
        [data-baseweb="select"] > div {background:#FFFFFF; border-color:#CBD6D0 !important}
        [data-baseweb="select"] > div:focus-within {border-color:#28543F !important; box-shadow:0 0 0 1px #28543F !important}
        input[type="checkbox"] {accent-color:#28543F}
        [data-testid="stCheckbox"] [role="checkbox"][aria-checked="true"] {background:#3A6F56 !important; border-color:#3A6F56 !important}
        div.stButton > button {background:#3A6F56; border:1px solid #3A6F56; color:#FFFFFF}
        div.stButton > button:hover {background:#28543F; border-color:#28543F; color:#FFFFFF}
        div.stButton > button:focus {box-shadow:0 0 0 2px #EBF2EE, 0 0 0 4px #28543F}
        h3 {font-size:14px !important; margin:0 !important}
        [data-testid="stPlotlyChart"], [data-testid="stVegaLiteChart"] {padding:0 !important}
        [data-testid="stVerticalBlockBorderWrapper"]:has(.trend-marker) [data-testid="stVegaLiteChart"] {border:1px solid #E6ECE8; border-radius:8px; padding:3px !important; overflow:hidden}
        .trend-subtitle {font-size:12.5px; font-weight:700; color:#1E3F2F; margin:9px 0 16px; padding-top:3px; line-height:1.35}
        [data-testid="stVerticalBlockBorderWrapper"]:has(.trend-marker) [data-testid="stVegaLiteChart"] {margin-top:10px}
        </style>
        """,
        unsafe_allow_html=True,
    )
    indicator_options = ["WFA", "HFA", "WFL/H"]
    if st.session_state.get("status_chart_indicator") not in indicator_options:
        st.session_state["status_chart_indicator"] = indicator_options[0]
    selected_indicator = st.session_state["status_chart_indicator"]
    if "include_normal_status" not in st.session_state:
        st.session_state["include_normal_status"] = False
    include_normal = st.session_state["include_normal_status"]
    st.markdown(
        '<div class="top-banner"><div class="banner-title"><span class="banner-eyebrow">WEIGHTTOGO • MUNICIPALITY OF BALAYAN</span><span class="banner-main">Nutrition &amp; Child Health Overview</span></div><span class="banner-pill">Live Summary</span></div>',
        unsafe_allow_html=True,
    )

    try:
        connection = create_psycopg_connection()
        try:
            years = fetch_options(
                connection,
                """
                SELECT DISTINCT LEFT(assessment_month, 4) AS value
                FROM etl.fact_health_trends
                ORDER BY value DESC
                """,
            )
            if not years:
                st.info("No nutritional-indicator records are available yet.")
                return

            barangays = fetch_options(
                connection,
                """
                SELECT DISTINCT barangay_name AS value
                FROM etl.fact_health_trends
                ORDER BY value
                """,
            )
            row = st.columns([3.4, 2.6], gap="small", vertical_alignment="center")
            filters = row[1].columns([0.75, 1.15, 1.15, 0.95], gap="small")
            year = filters[0].selectbox("Calendar year", years, label_visibility="collapsed")
            period = filters[1].selectbox("Period", ["Jan - Mar / Q1", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], label_visibility="collapsed")
            selected_barangay = filters[2].selectbox("Barangay", ["All barangays"] + barangays, label_visibility="collapsed")
            with filters[3]:
                if st.button("Refresh data", use_container_width=True):
                    st.rerun()
            barangay_filter = (
                None
                if selected_barangay == "All barangays"
                else selected_barangay
            )
            population_summary = fetch_period_population_summary(
                connection,
                year,
                period,
                barangay_filter,
            )
            supplement_dose_count = fetch_period_supplement_dose_count(
                connection,
                year,
                period,
                barangay_filter,
            )
            indicator_code = {"WFA": "WFA", "HFA": "HFA", "WFL/H": "WFL"}[
                selected_indicator
            ]
            case_rows = fetch_indicator_period_counts(
                connection,
                year,
                period,
                barangay_filter,
            )
            status_rows = fetch_nutritional_status_counts(
                connection,
                year,
                period,
                indicator_code,
                barangay_filter,
            )
            yearly_issue_rows = fetch_yearly_issue_trends(
                connection,
                year,
                barangay_filter,
            )
        finally:
            connection.close()
    except LoadValidationError as error:
        st.error(str(error))
        st.stop()
    except psycopg.Error as error:
        st.error(
            "The dashboard could not query the etl tables "
            f"({type(error).__name__}). Check that the schema is deployed and "
            "the configured database role has read access."
        )
        st.stop()

    indicator_labels = {
        "WFA": "WFA - Weight-for-age",
        "HFA": "HFA - Height-for-age",
        "WFL": "WFL/H - Weight-for-length/height",
    }
    status_colors = {
        "Underweight": "#D9822B",
        "Severely Underweight": "#C62828",
        "Overweight": "#7E57C2",
        "Obese": "#C62828",
        "Stunted": "#3A6F56",
        "Severely Stunted": "#C62828",
        "Wasted": "#D9822B",
        "Severely Wasted": "#C62828",
        "Unclassified": "#64746C",
        "Normal": "#28543F",
    }
    case_counts = {row["indicator"]: int(row["total_cases"]) for row in case_rows}
    indicator_data = [
        {
            "Indicator": label,
            "Cases": case_counts.get(code, 0),
        }
        for code, label in indicator_labels.items()
    ]
    status_data, status_total = build_nutritional_status_breakdown(
        status_rows,
        include_normal,
    )
    gender_data, age_data = build_demographic_breakdowns(population_summary)

    with row[0]:
        metrics = st.columns(5, gap="small")
        metrics[0].metric("Children Assessed", f"{population_summary['assessed_children']:,}")
        for index, metric_row in enumerate(indicator_data, start=1):
            metrics[index].metric(metric_row["Indicator"].split(" - ")[0], f"{metric_row['Cases']:,}")
        metrics[4].metric("Supplement Doses", f"{supplement_dose_count:,}")

    upper = st.columns(3, gap="small")
    demographic_charts = [("Gender distribution", gender_data, ["#28543F","#5E9478","#D9822B"]), ("Age bracket distribution", age_data, ["#28543F","#3A6F56","#5E9478","#8CB8A0","#D9822B","#C62828"])]
    for column, (title, data, colors) in zip(upper[:2], demographic_charts):
        card_key = "gender-distribution-card" if title == "Gender distribution" else "age-distribution-card"
        with column, st.container(border=True, key=card_key):
            marker_class = "gender-card-marker" if title == "Gender distribution" else "middle-card-marker"
            st.markdown(f'<span class="middle-card-marker {marker_class}"></span>', unsafe_allow_html=True)
            subtitle = (f"Breakdown of {population_summary['assessed_children']:,} assessed children" if title == "Gender distribution" else "Breakdown by age group (0–59 months)")
            st.markdown(f'<div class="middle-card-heading"><div class="card-title">{title}</div><div class="card-subtitle">{subtitle}</div></div>', unsafe_allow_html=True)
            detail = st.columns([0.85, 1.35], gap="small", vertical_alignment="center")
            if data and population_summary["assessed_children"]:
                order = [row["Category"] for row in data]
                chart = alt.Chart(pd.DataFrame(data)).mark_arc(innerRadius=30, outerRadius=61).encode(
                    theta=alt.Theta("Children:Q", stack=True),
                    color=alt.Color("Category:N", scale=alt.Scale(domain=order, range=colors[:len(order)]), legend=None),
                    tooltip=["Category:N", "Children:Q", "Share:N"],
                ).properties(height=145, width=145, padding={"left":4,"right":4,"top":4,"bottom":4}, background="#FFFFFF").configure_view(stroke=None)
                detail[0].altair_chart(chart, use_container_width=True, theme=None)
            with detail[1]:
                html = '<table class="small-table"><tr><th>Category</th><th>Children</th><th>Share</th></tr>'
                html += "".join(f"<tr><td>{escape(row['Category'])}</td><td>{row['Children']:,}</td><td>{row['Share']}</td></tr>" for row in data) + "</table>"
                st.markdown(html, unsafe_allow_html=True)
    with upper[2], st.container(border=True, key="status-distribution-card"):
        st.markdown('<span class="middle-card-marker"></span>', unsafe_allow_html=True)
        head = st.columns([1.35, 0.72, 1.18], gap="small", vertical_alignment="top")
        head[0].markdown('<div class="status-card-heading">Cases by nutritional status</div>', unsafe_allow_html=True)
        with head[1]:
            selected_indicator = st.selectbox("Status chart indicator", indicator_options, key="status_chart_indicator", label_visibility="collapsed")
        with head[2]:
            include_normal = st.checkbox("Include Normal", key="include_normal_status")
        indicator_code = {"WFA":"WFA","HFA":"HFA","WFL/H":"WFL"}[selected_indicator]
        connection = create_psycopg_connection()
        try:
            status_rows = fetch_nutritional_status_counts(
                connection, year, period, indicator_code, barangay_filter
            )
        finally:
            connection.close()
        status_data, status_total = build_nutritional_status_breakdown(status_rows, include_normal)
        detail = st.columns([0.85, 1.35], gap="small", vertical_alignment="center")
        if status_data:
            order = [r["Status"] for r in status_data]
            chart = alt.Chart(pd.DataFrame(status_data)).mark_arc(innerRadius=30, outerRadius=61).encode(
                theta=alt.Theta("Cases:Q", stack=True), color=alt.Color("Status:N", scale=alt.Scale(domain=order, range=[status_colors.get(s,"#64746C") for s in order]), legend=None),
                tooltip=["Status:N", "Cases:Q", "Share:N"],
            ).properties(height=145, width=145, padding={"left":4,"right":4,"top":4,"bottom":4}, background="#FFFFFF").configure_view(stroke=None)
            detail[0].altair_chart(chart, use_container_width=True, theme=None)
            html = '<table class="small-table"><tr><th>Status</th><th>Cases</th><th>Share</th></tr>' + "".join(f"<tr><td>{escape(r['Status'])}</td><td>{r['Cases']:,}</td><td>{r['Share']}</td></tr>" for r in status_data) + "</table>"
            detail[1].markdown(html, unsafe_allow_html=True)
        else:
            detail[1].caption("No cases for this selection.")

    with st.container(border=True):
        st.markdown('<span class="trend-marker"></span>', unsafe_allow_html=True)
        st.markdown(
            f'<div class="trend-title-line"><span class="card-title">Year-round nutritional issue trends</span>'
            f'<span style="font-size:12px;color:#64746C">Issue-status cases for {year} in {escape(selected_barangay)}; Jan-Mar combined. Selected period does not truncate annual trends.</span></div>',
            unsafe_allow_html=True,
        )
        trend_period_order = ["Jan - Mar"] + [
            datetime(year=int(year), month=month, day=1).strftime("%b")
            for month in range(4, 13)
        ]
        trend_columns = st.columns(3, gap="medium")
        trend_titles = {
            "WFA": "Weight-for-Age (WFA)",
            "HFA": "Height-for-Age (HFA)",
            "WFL": "Weight-for-Length/Height (WFL/H)",
        }
        for column, (indicator, indicator_label) in zip(
            trend_columns,
            (("WFA", "WFA"), ("HFA", "HFA"), ("WFL", "WFL/H")),
        ):
            with column:
                st.markdown(f'<div class="trend-subtitle">{trend_titles[indicator]}</div>', unsafe_allow_html=True)
                trend_data = build_indicator_issue_trend_data(
                    yearly_issue_rows,
                    indicator,
                    year,
                )
                if trend_data.empty:
                    st.info("No non-normal records for this indicator.")
                    continue
                status_order = list(trend_data["Status"].drop_duplicates())
                line_chart = (
                    alt.Chart(trend_data)
                    .mark_line(point=True, strokeWidth=2.2)
                    .encode(
                        x=alt.X(
                            "Period:N",
                            sort=trend_period_order,
                            title=None,
                            axis=alt.Axis(
                                labelAngle=-35,
                                labelLimit=90,
                                labelFontSize=10,
                            ),
                        ),
                        y=alt.Y(
                            "Cases:Q",
                            title="Cases",
                            scale=alt.Scale(zero=True),
                            axis=alt.Axis(format=",.0f", tickCount=4),
                        ),
                        color=alt.Color(
                            "Status:N",
                            sort=status_order,
                            scale=alt.Scale(
                                domain=status_order,
                                range=[
                                    status_colors.get(status, "#64746C")
                                    for status in status_order
                                ],
                            ),
                            legend=alt.Legend(
                                title="Status",
                                orient="bottom",
                                columns=2,
                                offset=4,
                                labelLimit=130,
                            ),
                        ),
                        tooltip=[
                            alt.Tooltip("Period:N", title="Period"),
                            alt.Tooltip("Status:N", title="Nutritional status"),
                            alt.Tooltip(
                                "Cases:Q",
                                format=",",
                                title="Cases",
                            ),
                        ],
                    )
                    .properties(height=195, padding={"left":28,"right":8,"top":6,"bottom":2}, background="#FFFFFF")
                    .configure_view(stroke=None)
                    .configure_axis(
                        labelColor="#64746C",
                        titleColor="#1E3F2F",
                        gridColor="#E7EDE9",
                        domainColor="#CBD6D0",
                        labelFontSize=10,
                        titleFontSize=11,
                    )
                    .configure_legend(
                        labelColor="#64746C",
                        titleColor="#1E3F2F",
                        labelFontSize=10,
                        titleFontSize=11,
                    )
                )
                st.altair_chart(line_chart, use_container_width=True, theme=None)


if __name__ == "__main__":
    main()
