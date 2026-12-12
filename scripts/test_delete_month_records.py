import unittest
from datetime import date

from scripts.delete_month_records import build_deletes, month_window


class TestDeleteMonthRecords(unittest.TestCase):
    def test_month_window_is_half_open(self):
        start, end = month_window("2026-10")
        self.assertEqual(start, date(2026, 10, 1))
        self.assertEqual(end, date(2026, 11, 1))

    def test_december_window_rolls_over_the_year(self):
        start, end = month_window("2026-12")
        self.assertEqual(start, date(2026, 12, 1))
        self.assertEqual(end, date(2027, 1, 1))

    def test_deletes_operational_tables_without_audit(self):
        deletes = build_deletes("2026-10", ["batch-1"], include_audit=False)
        tables = [name for name, _, _ in deletes]
        self.assertEqual(
            tables,
            [
                "etl.fact_health_trends",
                "etl.fact_assessment",
                "etl.fact_supplement",
                "etl.dim_child",
            ],
        )
        for _, statement, _ in deletes:
            self.assertIn("WHERE", statement)

    def test_audit_deletes_come_after_operational_deletes(self):
        deletes = build_deletes("2026-10", ["batch-1"], include_audit=True)
        tables = [name for name, _, _ in deletes]
        self.assertEqual(
            tables,
            [
                "etl.fact_health_trends",
                "etl.fact_assessment",
                "etl.fact_supplement",
                "etl.dim_child",
                "etl.transformation_profiles",
                "etl.transformation_quarantine",
                "etl.transformation_runs",
            ],
        )

    def test_no_batch_ids_skips_batch_scoped_tables(self):
        deletes = build_deletes("2026-10", [], include_audit=True)
        tables = [name for name, _, _ in deletes]
        self.assertNotIn("etl.dim_child", tables)
        self.assertNotIn("etl.transformation_runs", tables)


if __name__ == "__main__":
    unittest.main()
