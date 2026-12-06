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

    st.set_page_config(
        page_title="WeighToGo | Health Overview",
        page_icon="W",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    st.markdown(
        """
        <style>
        :root {
            --ink: #172B4D;
            --muted: #667085;
            --canvas: #F4F7FA;
            --surface: #FFFFFF;
            --line: #E4EAF0;
            --teal: #148A8A;
            --blue: #4776C5;
            --amber: #E5A33B;
        }
        [data-testid="stAppViewContainer"] { background: var(--canvas); }
        [data-testid="stHeader"] { background: rgba(244,247,250,.9); }
        [data-testid="stSidebar"], [data-testid="collapsedControl"] { display:none; }
        .block-container { max-width: 1440px; padding-top: 2rem; padding-bottom: 3rem; }
        .hero {
            padding: 1.65rem 1.9rem; margin-bottom: 1.2rem;
            border: 1px solid #DCE7EE; border-radius: 18px;
            background: linear-gradient(115deg, #102B46 0%, #17435A 72%, #176B70 100%);
            box-shadow: 0 8px 26px rgba(23,43,77,.10);
        }
        .hero-kicker { margin: 0 0 .45rem; color: #A9D9D5; font-size: .72rem;
            font-weight: 700; letter-spacing: .13em; text-transform: uppercase; }
        .hero h1.hero-title { margin: 0; color: #fff !important; font-size: 1.8rem;
            font-weight: 700;
            letter-spacing: -.025em; }
        .hero-copy { margin: .45rem 0 0; color: #D4E2EB; font-size: .96rem; }
        [data-testid="stMetric"] {
            min-height: 116px; padding: 1rem 1.15rem; background: var(--surface);
            border: 1px solid var(--line); border-radius: 14px;
            box-shadow: 0 3px 12px rgba(23,43,77,.045);
        }
        [data-testid="stMetricLabel"] p { color: var(--muted); font-weight: 600; }
        [data-testid="stMetricValue"] { color: var(--ink); font-weight: 700; }
        [data-testid="stVerticalBlockBorderWrapper"] {
            background: var(--surface); border: 1px solid var(--line);
            border-radius: 16px; box-shadow: 0 3px 12px rgba(23,43,77,.04);
        }
        h2, h3 { color: var(--ink); }
        [data-testid="stCaptionContainer"] { color: var(--muted); }
        [data-baseweb="select"] > div { border-radius: 9px; border-color: #D5DEE7; }
        div.stButton > button { border-radius: 9px; border-color: #D5DEE7;
            color: var(--ink); font-weight: 600; }
        div.stButton > button:hover { border-color: var(--teal); color: var(--teal); }
        @media (max-width: 700px) {
            .block-container { padding: 1rem 1rem 2rem; }
            .hero { padding: 1.25rem; }
            .hero-title { font-size: 1.45rem; }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    st.markdown(
        """
        <section class="hero">
            <p class="hero-kicker">WeighToGo | Executive overview</p>
            <h1 class="hero-title">Nutrition &amp; Child Health Overview</h1>
            <p class="hero-copy">Assessment, supplementation, and child demographics at a glance.</p>
        </section>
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
            filter_columns = st.columns([1, 1.2, 1.8], gap="medium")
            year = filter_columns[0].selectbox("Calendar year", years)
            period = filter_columns[1].selectbox(
                "Period",
                [
                    "Jan - Mar / Q1", "Apr", "May", "Jun", "Jul", "Aug",
                    "Sep", "Oct", "Nov", "Dec",
                ],
            )
            selected_barangay = filter_columns[2].selectbox(
                "Barangay",
                ["All barangays"] + barangays,
            )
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
        "Underweight": "#D08A17",
        "Severely Underweight": "#B42318",
        "Overweight": "#7A55A3",
        "Obese": "#B5475B",
        "Stunted": "#4776C5",
        "Severely Stunted": "#204A87",
        "Wasted": "#148A8A",
        "Severely Wasted": "#0E5B5B",
        "Unclassified": "#667085",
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

    st.markdown(f"### {period} {year}")
    st.caption(
        "January, February, and March are combined in Q1. Indicator cases may overlap; "
        "a child may contribute a case to more than one indicator. "
        f"Barangay: {selected_barangay}."
    )
    metrics = st.columns(5, gap="medium")
    metrics[0].metric(
        "Children Assessed",
        f"{population_summary['assessed_children']:,}",
    )
    for index, row in enumerate(indicator_data, start=1):
        metrics[index].metric(row["Indicator"], f"{row['Cases']:,}")
    metrics[4].metric("Supplement Doses Given", f"{supplement_dose_count:,}")

    if st.button("Refresh data"):
        st.rerun()
    st.caption(f"Updated {datetime.now().astimezone().strftime('%b %d, %Y at %I:%M %p')}")

    with st.container(border=True):
        st.subheader("Assessed children by gender and age")
        st.caption(
            "Each child is counted once using their most recent assessment "
            "within the selected period."
        )
        st.caption(
            f"Breakdown of {population_summary['assessed_children']:,} assessed children."
        )
        demographic_columns = st.columns(2, gap="large")
        demographic_charts = (
            (
                "Gender distribution",
                gender_data,
                ["#148A8A", "#4776C5", "#98A2B3"],
            ),
            (
                "Age bracket distribution",
                age_data,
                [
                    "#204A87",
                    "#4776C5",
                    "#148A8A",
                    "#64A89A",
                    "#D08A17",
                    "#B5475B",
                ],
            ),
        )
        for column, (title, data, colors) in zip(
            demographic_columns,
            demographic_charts,
        ):
            with column:
                st.markdown(f"#### {title}")
                detail_columns = st.columns([1.1, 1.3], gap="medium")
                if data and population_summary["assessed_children"]:
                    with detail_columns[0]:
                        chart_data = pd.DataFrame(data)
                        category_order = [row["Category"] for row in data]
                        chart = (
                            alt.Chart(chart_data)
                            .mark_arc(
                                innerRadius=72,
                                outerRadius=128,
                                cornerRadius=3,
                            )
                            .encode(
                                theta=alt.Theta("Children:Q", stack=True),
                                color=alt.Color(
                                    "Category:N",
                                    sort=category_order,
                                    scale=alt.Scale(
                                        domain=category_order,
                                        range=colors[: len(category_order)],
                                    ),
                                    legend=None,
                                ),
                                tooltip=[
                                    alt.Tooltip("Category:N", title="Group"),
                                    alt.Tooltip(
                                        "Children:Q",
                                        format=",",
                                        title="Children",
                                    ),
                                    alt.Tooltip("Share:N", title="Share"),
                                ],
                            )
                            .properties(height=320, background="#FFFFFF")
                            .configure_view(stroke=None)
                        )
                        st.altair_chart(chart, width="stretch", theme=None)
                else:
                    with detail_columns[0]:
                        st.info("No assessed children for this filter selection.")

                with detail_columns[1]:
                    legend_header = st.columns([3, 1, 1], gap="small")
                    legend_header[0].markdown("**Category**")
                    legend_header[1].markdown("**Children**")
                    legend_header[2].markdown("**Share**")
                    st.divider()
                    for row, color in zip(data, colors):
                        legend_columns = st.columns([3, 1, 1], gap="small")
                        legend_columns[0].markdown(
                            f'<span style="display:inline-block;width:10px;'
                            f'height:10px;border-radius:50%;margin-right:8px;'
                            f'background-color:{color};"></span>'
                            f'{escape(row["Category"])}',
                            unsafe_allow_html=True,
                        )
                        legend_columns[1].markdown(
                            f"**{row['Children']:,}**"
                        )
                        legend_columns[2].markdown(f"**{row['Share']}**")

    with st.container(border=True):
        st.subheader("Cases by nutritional status")
        status_columns = st.columns([1.15, 1.6], gap="large")
        with status_columns[1]:
            status_controls = st.columns([1.5, 1], gap="medium")
            selected_indicator = status_controls[0].selectbox(
                "Status chart indicator",
                indicator_options,
                key="status_chart_indicator",
            )
            include_normal = status_controls[1].checkbox(
                "Include Normal",
                key="include_normal_status",
                help="Include normal cases in the chart total and percentages.",
            )
            st.caption(
                f"{status_total:,} {selected_indicator} cases for "
                f"{selected_barangay} during {period} {year}."
            )
            if status_data:
                legend_header = st.columns([3, 1, 1], gap="medium")
                legend_header[0].markdown("**Nutritional status**")
                legend_header[1].markdown("**Cases**")
                legend_header[2].markdown("**Share**")
                st.divider()
                for row in status_data:
                    legend_columns = st.columns([3, 1, 1], gap="medium")
                    color = status_colors.get(row["Status"], "#667085")
                    legend_columns[0].markdown(
                        f'<span style="display:inline-block;width:10px;'
                        f'height:10px;border-radius:50%;margin-right:9px;'
                        f'background-color:{color};"></span>'
                        f'{escape(row["Status"])}',
                        unsafe_allow_html=True,
                    )
                    legend_columns[1].markdown(f"**{row['Cases']:,}**")
                    legend_columns[2].markdown(f"**{row['Share']}**")
            else:
                st.info(
                    "No nutritional-status cases were recorded for this "
                    "indicator and filter selection."
                )
        with status_columns[0]:
            if status_data:
                data = pd.DataFrame(status_data)
                status_order = [row["Status"] for row in status_data]
                status_chart = (
                    alt.Chart(data)
                    .mark_arc(innerRadius=88, outerRadius=145, cornerRadius=3)
                    .encode(
                        theta=alt.Theta("Cases:Q", stack=True),
                        color=alt.Color(
                            "Status:N",
                            sort=status_order,
                            scale=alt.Scale(
                                domain=status_order,
                                range=[
                                    status_colors.get(status, "#667085")
                                    for status in status_order
                                ],
                            ),
                            legend=None,
                        ),
                        tooltip=[
                            alt.Tooltip(
                                "Status:N",
                                title="Nutritional status",
                            ),
                            alt.Tooltip(
                                "Cases:Q",
                                format=",",
                                title="Cases",
                            ),
                            alt.Tooltip("Share:N", title="Share"),
                        ],
                    )
                    .properties(height=370, background="#FFFFFF")
                    .configure_view(stroke=None)
                )
                st.altair_chart(status_chart, width="stretch", theme=None)
            else:
                st.info("No cases to chart for this filter selection.")

    with st.container(border=True):
        st.subheader("Year-round nutritional issue trends")
        st.caption(
            f"Issue-status cases for {year} in {selected_barangay}. "
            "January through March are combined as Jan - Mar; the selected "
            "period filter does not truncate these annual trends."
        )
        trend_period_order = ["Jan - Mar"] + [
            datetime(year=int(year), month=month, day=1).strftime("%b")
            for month in range(4, 13)
        ]
        trend_columns = st.columns(3, gap="large")
        for column, (indicator, indicator_label) in zip(
            trend_columns,
            (("WFA", "WFA"), ("HFA", "HFA"), ("WFL", "WFL/H")),
        ):
            with column:
                st.markdown(f"#### {indicator_label}")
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
                                    status_colors.get(status, "#667085")
                                    for status in status_order
                                ],
                            ),
                            legend=alt.Legend(
                                title="Status",
                                orient="bottom",
                                columns=2,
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
                    .properties(height=320, background="#FFFFFF")
                    .configure_view(stroke=None)
                    .configure_axis(
                        labelColor="#475467",
                        titleColor="#172B4D",
                        gridColor="#E9EEF3",
                        domainColor="#D5DEE7",
                        labelFontSize=10,
                        titleFontSize=11,
                    )
                    .configure_legend(
                        labelColor="#475467",
                        titleColor="#172B4D",
                        labelFontSize=10,
                        titleFontSize=11,
                    )
                )
                st.altair_chart(line_chart, width="stretch", theme=None)


if __name__ == "__main__":
    main()
