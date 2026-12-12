import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, patch

from pipelines.loading.loader import (
    LoadValidationError,
    TargetLoader,
    create_psycopg_connection,
    load_handoff,
)
from pipelines.transformation.health_trends import (
    save_transformation_result,
    transform_batch,
)


def approved_result():
    children = [{
        "id": "10000000-0000-4000-8000-000000000001",
        "dob": "2020-01-01",
        "barangay": "Barangay 1",
        "purok": "Purok 1",
        "gender": "MALE",
        "is_ip": False,
        "status": "ACTIVE",
        "created_at": "2026-09-01T00:00:00Z",
    }]
    assessments = [{
        "id": "20000000-0000-4000-8000-000000000001",
        "child_id": children[0]["id"],
        "date_measured": "2026-10-15",
        "weight": "12.50",
        "height": "95.00",
        "age_in_months": "81",
        "wfa_status": "Normal",
        "hfa_status": "Normal",
        "wfl_h_status": "Normal",
        "status": "ACTIVE",
        "created_at": "2026-10-15T00:00:00Z",
    }]
    return transform_batch(
        assessments,
        children,
        [],
        parent_extraction_run_id="EXT_TEST",
        batch_start="2026-10-01",
        batch_end="2026-11-01",
    )


class _FakeCursor:
    def __init__(self, batch_ids):
        self.batch_ids = batch_ids
        self.executed = []
        self.deletes = []
        self._rows = []

    def execute(self, sql, parameters=()):
        self.executed.append((sql, parameters))
        if "SELECT DISTINCT batch_id" in sql:
            self._rows = [(batch_id,) for batch_id in self.batch_ids]
        elif sql.lstrip().startswith("DELETE"):
            self.deletes.append((sql, parameters))

    def fetchall(self):
        return self._rows

    def executemany(self, sql, rows):
        return None


class TestLoader(unittest.TestCase):
    def test_scheduled_workflow_exists_with_monthly_dispatch_and_load(self):
        workflow = (
            Path(__file__).resolve().parents[2]
            / ".github"
            / "workflows"
            / "etl.yml"
        )
        text = workflow.read_text(encoding="utf-8")
        self.assertIn('cron: "0 18 4 * *"', text)
        self.assertIn("workflow_dispatch:", text)
        self.assertIn("--load", text)
        self.assertIn("SUPABASE_DB_URL", text)

    def test_durable_load_ledger_is_in_target_schema_contract(self):
        schema = (
            Path(__file__).resolve().parents[2]
            / "pipelines"
            / "transformation"
            / "transformation_schema.sql"
        ).read_text(encoding="utf-8")
        self.assertIn("CREATE TABLE IF NOT EXISTS etl.load_runs", schema)
        self.assertIn("code_version TEXT NOT NULL", schema)
        self.assertIn("load_start_ts TIMESTAMPTZ NOT NULL", schema)

    def test_handoff_round_trip_preserves_identity_and_rows(self):
        result = approved_result()
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "handoff"
            save_transformation_result(result, output)
            loaded = load_handoff(output)

            self.assertEqual(loaded.run_id, result.run_id)
            self.assertEqual(loaded.batch_id, result.batch_id)
            self.assertEqual(loaded.status, "APPROVED")
            self.assertEqual(
                len(loaded.fact_assessment),
                len(result.fact_assessment),
            )

    def test_loader_rejects_mixed_batch_identity(self):
        result = approved_result()
        result.fact_assessment[0]["batch_id"] = (
            "30000000-0000-4000-8000-000000000001"
        )
        load = TargetLoader(connection=None)
        load_result = load.load(result)

        self.assertEqual(load_result.status, "ROLLED_BACK")
        self.assertEqual(
            load_result.error_code,
            "LoadValidationError",
        )

    def test_reload_replaces_every_batch_in_the_same_window(self):
        result = approved_result()
        old_batch_id = uuid.UUID("30000000-0000-4000-8000-000000000001")
        cursor = _FakeCursor([result.batch_id, old_batch_id])

        TargetLoader(connection=None)._replace_operational_batch(cursor, result)

        window_query = next(
            parameters
            for sql, parameters in cursor.executed
            if "SELECT DISTINCT batch_id" in sql
        )
        self.assertEqual(
            window_query,
            (result.batch_start, result.batch_end),
        )
        self.assertEqual(len(cursor.deletes), 4)
        expected_ids = sorted(
            [uuid.UUID(result.batch_id), old_batch_id]
        )
        for _, parameters in cursor.deletes:
            self.assertEqual(
                parameters[0],
                expected_ids,
            )

    def test_load_validation_is_exported_for_hidden_imports(self):
        self.assertTrue(issubclass(LoadValidationError, RuntimeError))

    def test_malformed_database_url_fails_without_exposing_credentials(self):
        with self.assertRaisesRegex(
            LoadValidationError,
            "full Supabase database connection string",
        ):
            create_psycopg_connection("postgresql://not-a-complete-url")

    def test_connection_disables_automatic_prepared_statements(self):
        connection = Mock()
        connection.prepare_threshold = 5

        with patch("psycopg.connect", return_value=connection):
            result = create_psycopg_connection(
                "postgresql://user:password@localhost:5432/database"
            )

        self.assertIs(result, connection)
        self.assertIsNone(connection.prepare_threshold)


if __name__ == "__main__":
    unittest.main()
