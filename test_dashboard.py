import unittest

from dashboard import (
    build_demographic_breakdowns,
    build_indicator_issue_trend_data,
    build_nutritional_status_breakdown,
    fetch_indicator_period_counts,
    fetch_nutritional_status_counts,
    fetch_period_population_summary,
    fetch_period_supplement_dose_count,
    fetch_yearly_issue_trends,
)


class FakeCursor:
    def __init__(self):
        self.query = None
        self.parameters = None

    def __enter__(self):
        return self

    def __exit__(self, exception_type, exception, traceback):
        return False

    def execute(self, query, parameters=()):
        self.query = query
        self.parameters = parameters

    def fetchall(self):
        return []

    def fetchone(self):
        if "AS assessed_children" in self.query:
            return {
                "assessed_children": 10,
                "girls": 5,
                "boys": 4,
                "unknown_gender": 1,
                "age_0_11": 1,
                "age_12_23": 2,
                "age_24_35": 3,
                "age_36_47": 2,
                "age_48_59": 1,
                "age_60_plus": 1,
            }
        if "AS total_doses" in self.query:
            return {"total_doses": 24}
        return {"total": 12}


class FakeConnection:
    def __init__(self):
        self.last_cursor = None

    def cursor(self, row_factory=None):
        self.last_cursor = FakeCursor()
        return self.last_cursor


class TestDashboard(unittest.TestCase):
    def test_demographic_breakdowns_include_counts_shares_and_optional_60_plus(self):
        gender, age = build_demographic_breakdowns(
            {
                "assessed_children": 10,
                "girls": 5,
                "boys": 4,
                "unknown_gender": 1,
                "age_0_11": 1,
                "age_12_23": 2,
                "age_24_35": 3,
                "age_36_47": 2,
                "age_48_59": 2,
                "age_60_plus": 0,
            }
        )

        self.assertEqual(
            gender,
            [
                {"Category": "Girls", "Children": 5, "Share": "50.0%"},
                {"Category": "Boys", "Children": 4, "Share": "40.0%"},
                {
                    "Category": "Unknown gender",
                    "Children": 1,
                    "Share": "10.0%",
                },
            ],
        )
        self.assertEqual(len(age), 5)
        self.assertEqual(
            age[0],
            {"Category": "0-11 months", "Children": 1, "Share": "10.0%"},
        )

    def test_demographic_breakdowns_handle_empty_selection_and_60_plus(self):
        gender, age = build_demographic_breakdowns(
            {
                "assessed_children": 0,
                "girls": 0,
                "boys": 0,
                "unknown_gender": 0,
                "age_0_11": 0,
                "age_12_23": 0,
                "age_24_35": 0,
                "age_36_47": 0,
                "age_48_59": 0,
                "age_60_plus": 0,
            }
        )

        self.assertTrue(all(row["Share"] == "0.0%" for row in gender + age))
        self.assertEqual(len(age), 5)

        _, age_with_older_children = build_demographic_breakdowns(
            {
                "assessed_children": 2,
                "girls": 1,
                "boys": 1,
                "unknown_gender": 0,
                "age_0_11": 1,
                "age_12_23": 0,
                "age_24_35": 0,
                "age_36_47": 0,
                "age_48_59": 0,
                "age_60_plus": 1,
            }
        )
        self.assertEqual(age_with_older_children[-1]["Share"], "50.0%")
        self.assertEqual(age_with_older_children[-1]["Children"], 1)

    def test_yearly_issue_trends_exclude_normal_and_filter_barangay(self):
        connection = FakeConnection()

        rows = fetch_yearly_issue_trends(
            connection,
            year="2026",
            barangay="Barangay 1",
        )

        self.assertEqual(rows, [])
        self.assertEqual(
            connection.last_cursor.parameters,
            ["2026-01", "2027-01", "Barangay 1"],
        )
        self.assertIn(
            "UPPER(TRIM(nutritional_status)) <> 'NORMAL'",
            connection.last_cursor.query,
        )
        self.assertIn("GROUP BY indicator, assessment_month, nutritional_status",
                      connection.last_cursor.query)
        self.assertIn("barangay_name = %s", connection.last_cursor.query)

    def test_issue_trend_data_combines_q1_fills_periods_and_omits_normal(self):
        rows = [
            {
                "indicator": "WFA",
                "assessment_month": "2026-01",
                "nutritional_status": "UNDERWEIGHT",
                "total_count": 2,
            },
            {
                "indicator": "WFA",
                "assessment_month": "2026-02",
                "nutritional_status": "UNDERWEIGHT",
                "total_count": 3,
            },
            {
                "indicator": "WFA",
                "assessment_month": "2026-03",
                "nutritional_status": "NORMAL",
                "total_count": 20,
            },
            {
                "indicator": "WFA",
                "assessment_month": "2026-04",
                "nutritional_status": "SEVERELY UNDERWEIGHT",
                "total_count": 4,
            },
            {
                "indicator": "HFA",
                "assessment_month": "2026-01",
                "nutritional_status": "STUNTED",
                "total_count": 5,
            },
            {
                "indicator": "WFA",
                "assessment_month": "2025-12",
                "nutritional_status": "UNDERWEIGHT",
                "total_count": 100,
            },
        ]

        chart_data = build_indicator_issue_trend_data(rows, "WFA", "2026")

        self.assertEqual(len(chart_data), 20)
        self.assertEqual(
            list(chart_data["Period"].drop_duplicates()),
            [
                "Jan - Mar", "Apr", "May", "Jun", "Jul",
                "Aug", "Sep", "Oct", "Nov", "Dec",
            ],
        )
        self.assertEqual(set(chart_data["Status"]), {
            "Underweight",
            "Severely Underweight",
        })
        self.assertEqual(
            chart_data.loc[
                (chart_data["Period"] == "Jan - Mar")
                & (chart_data["Status"] == "Underweight"),
                "Cases",
            ].iloc[0],
            5,
        )
        self.assertEqual(
            chart_data.loc[
                (chart_data["Period"] == "May")
                & (chart_data["Status"] == "Underweight"),
                "Cases",
            ].iloc[0],
            0,
        )

    def test_indicator_period_counts_combine_q1_months(self):
        connection = FakeConnection()

        rows = fetch_indicator_period_counts(
            connection,
            year="2026",
            period="Jan - Mar / Q1",
        )

        self.assertEqual(rows, [])
        self.assertEqual(connection.last_cursor.parameters, ["2026-01", "2026-04"])
        self.assertIn("SUM(total_count) AS total_cases", connection.last_cursor.query)
        self.assertIn("GROUP BY indicator", connection.last_cursor.query)

    def test_population_summary_scopes_to_period_barangay_and_unique_children(self):
        connection = FakeConnection()

        summary = fetch_period_population_summary(
            connection,
            year="2026",
            period="Jan - Mar / Q1",
            barangay="Barangay 1",
        )

        self.assertEqual(summary["assessed_children"], 10)
        self.assertEqual(
            connection.last_cursor.parameters,
            ["2026-01", "2026-04", "Barangay 1"],
        )
        self.assertIn("DISTINCT ON (source_child_id)", connection.last_cursor.query)
        self.assertIn("dc.barangay_name = %s", connection.last_cursor.query)
        self.assertIn("age_months BETWEEN 48 AND 59", connection.last_cursor.query)

    def test_supplement_dose_count_scopes_to_period_and_barangay(self):
        connection = FakeConnection()

        total = fetch_period_supplement_dose_count(
            connection,
            year="2026",
            period="Apr",
            barangay="Barangay 1",
        )

        self.assertEqual(total, 24)
        self.assertEqual(
            connection.last_cursor.parameters,
            ["2026-04", "2026-05", "Barangay 1"],
        )
        self.assertIn("fs.supplement_month >= %s", connection.last_cursor.query)
        self.assertIn("dc.barangay_name = %s", connection.last_cursor.query)
        self.assertIn("COUNT(*) AS total_doses", connection.last_cursor.query)

    def test_indicator_period_counts_filter_by_barangay(self):
        connection = FakeConnection()

        fetch_indicator_period_counts(
            connection,
            year="2026",
            period="Jan - Mar / Q1",
            barangay="Barangay 1",
        )

        self.assertEqual(
            connection.last_cursor.parameters,
            ["2026-01", "2026-04", "Barangay 1"],
        )
        self.assertIn("barangay_name = %s", connection.last_cursor.query)

    def test_nutritional_status_counts_filter_period_indicator_and_barangay(self):
        connection = FakeConnection()

        rows = fetch_nutritional_status_counts(
            connection,
            year="2026",
            period="Apr",
            indicator="WFL",
            barangay="Barangay 1",
        )

        self.assertEqual(rows, [])
        self.assertEqual(
            connection.last_cursor.parameters,
            ["2026-04", "2026-05", "WFL", "Barangay 1"],
        )
        self.assertIn("indicator = %s", connection.last_cursor.query)
        self.assertIn("GROUP BY nutritional_status", connection.last_cursor.query)
        self.assertIn("barangay_name = %s", connection.last_cursor.query)

    def test_status_breakdown_toggle_recalculates_counts_and_percentages(self):
        rows = [
            {"nutritional_status": "NORMAL", "total_cases": 900},
            {"nutritional_status": "UNDERWEIGHT", "total_cases": 100},
        ]

        issues_only, issues_total = build_nutritional_status_breakdown(
            rows,
            include_normal=False,
        )
        all_statuses, all_total = build_nutritional_status_breakdown(
            rows,
            include_normal=True,
        )

        self.assertEqual(issues_total, 100)
        self.assertEqual(issues_only[0]["Status"], "Underweight")
        self.assertEqual(issues_only[0]["Share"], "100.0%")
        self.assertEqual(all_total, 1000)
        self.assertEqual(
            {row["Status"]: row["Share"] for row in all_statuses},
            {"Normal": "90.0%", "Underweight": "10.0%"},
        )

    def test_indicator_period_counts_cover_december_to_next_january(self):
        connection = FakeConnection()

        fetch_indicator_period_counts(connection, year="2026", period="Dec")

        self.assertEqual(connection.last_cursor.parameters, ["2026-12", "2027-01"])

    def test_indicator_period_counts_reject_unsupported_period(self):
        with self.assertRaises(ValueError):
            fetch_indicator_period_counts(
                FakeConnection(),
                year="2026",
                period="January",
            )

if __name__ == "__main__":
    unittest.main()
