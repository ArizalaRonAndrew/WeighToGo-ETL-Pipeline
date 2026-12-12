import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from pipelines.loading.loader import LoadValidationError
from scripts.load_handoff import latest_handoff, resolve_handoff


class TestLoadHandoff(unittest.TestCase):
    def _make_handoff(self, root: Path, period: str, run_id: str) -> Path:
        path = root / "data" / "transformed" / period / run_id
        path.mkdir(parents=True)
        (path / "run_summary.csv").write_text("run_id\n", encoding="utf-8")
        return path

    def test_latest_handoff_returns_newest_complete_run(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            older = self._make_handoff(root, "2026-10", "older")
            newer = self._make_handoff(root, "2026-10", "newer")
            now = time.time()
            older.joinpath("run_summary.csv").touch()
            newer.joinpath("run_summary.csv").touch()
            os.utime(older / "run_summary.csv", (now - 10, now - 10))
            os.utime(newer / "run_summary.csv", (now, now))

            with patch("scripts.load_handoff.ROOT", root):
                self.assertEqual(latest_handoff("2026-10"), newer)

    def test_latest_handoff_skips_directories_without_summary(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            complete = self._make_handoff(root, "2026-10", "complete")
            incomplete = root / "data" / "transformed" / "2026-10" / "incomplete"
            incomplete.mkdir(parents=True)

            with patch("scripts.load_handoff.ROOT", root):
                self.assertEqual(latest_handoff("2026-10"), complete)

    def test_missing_period_directory_fails_clearly(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch("scripts.load_handoff.ROOT", Path(temp_dir)):
                with self.assertRaisesRegex(
                    LoadValidationError,
                    "No transformed output directory found",
                ):
                    latest_handoff("2026-10")

    def test_explicit_directory_must_have_run_summary(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            handoff = root / "handoff"
            handoff.mkdir()

            with patch("scripts.load_handoff.ROOT", root):
                with self.assertRaisesRegex(
                    LoadValidationError,
                    "no run_summary.csv",
                ):
                    resolve_handoff(None, str(handoff))

    def test_requires_period_or_directory(self):
        with self.assertRaisesRegex(
            LoadValidationError,
            "Provide --period or --directory",
        ):
            resolve_handoff(None, None)


if __name__ == "__main__":
    unittest.main()
