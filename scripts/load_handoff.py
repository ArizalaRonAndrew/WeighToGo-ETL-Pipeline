"""Load an existing Stage 2 transformation handoff into the etl target.

Use this when extract+transform was run without ``--load`` and you want to
load the saved handoff later.

Examples (from the repository root):

    # Load the newest handoff saved for October
    python -m scripts.load_handoff --period 2026-10

    # Load one exact run directory
    python -m scripts.load_handoff --directory data/transformed/2026-10/<run_id>
"""

import argparse
import sys
from pathlib import Path
from typing import Optional

from pipelines.loading.loader import LoadValidationError, TargetLoader


ROOT = Path(__file__).resolve().parents[1]


def latest_handoff(period: str) -> Path:
    """Return the newest complete handoff directory for a YYYY-MM period."""
    period_dir = ROOT / "data" / "transformed" / period
    if not period_dir.is_dir():
        raise LoadValidationError(
            f"No transformed output directory found for {period}: {period_dir}"
        )

    candidates = [
        path
        for path in period_dir.iterdir()
        if path.is_dir() and (path / "run_summary.csv").is_file()
    ]
    if not candidates:
        raise LoadValidationError(
            f"No complete handoff with run_summary.csv found under {period_dir}"
        )
    return max(candidates, key=lambda path: path.stat().st_mtime)


def resolve_handoff(
    period: Optional[str],
    directory: Optional[str],
) -> Path:
    if directory:
        path = Path(directory).expanduser()
        if not path.is_absolute():
            path = ROOT / path
        path = path.resolve()
        if not (path / "run_summary.csv").is_file():
            raise LoadValidationError(
                f"Handoff directory has no run_summary.csv: {path}"
            )
        return path
    if period:
        return latest_handoff(period)
    raise LoadValidationError("Provide --period or --directory")


def load_saved_handoff(handoff_directory: Path):
    """Load the handoff and return the loader result."""
    return TargetLoader().load_handoff(handoff_directory)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Load an existing extract+transform handoff into the PostgreSQL "
            "etl target without re-extracting or re-transforming."
        )
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--period",
        help="Load the newest handoff for a month in YYYY-MM format",
    )
    source.add_argument(
        "--directory",
        help="Load a specific handoff directory containing run_summary.csv",
    )
    args = parser.parse_args()

    try:
        handoff = resolve_handoff(args.period, args.directory)
        print(f"Handoff: {handoff}")
        result = load_saved_handoff(handoff)
    except (RuntimeError, ValueError, OSError) as error:
        print(f"Load failed: {error}", file=sys.stderr)
        return 1

    print(f"Load status: {result.status}; load_run_id={result.load_run_id}")
    if result.status == "COMMITTED":
        return 0
    if result.status == "AUDIT_ONLY":
        print(
            "The handoff was not APPROVED; only audit rows were written.",
            file=sys.stderr,
        )
        return 2
    print(
        f"Load did not commit: {result.error_summary or result.status}",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
