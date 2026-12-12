"""Safely delete one month of ETL target records so it can be reloaded.

The script is a dry run unless ``--execute`` is supplied. It only targets:

* ``etl.fact_assessment`` rows whose ``assessment_month`` is the period
* ``etl.fact_supplement`` rows whose ``supplement_month`` is the period
* ``etl.fact_health_trends`` rows whose ``assessment_month`` is the period
* ``etl.dim_child`` rows belonging to batches for that period

With ``--include-audit`` it also deletes the period's
``etl.transformation_profiles``, ``etl.transformation_quarantine``, and
``etl.transformation_runs`` rows. Audit deletion is irreversible and is off by
default so run history is retained.

Usage (from the repository root):

    # Show matching rows without deleting anything
    python -m scripts.delete_month_records --period 2026-10

    # Delete the operational October rows
    python -m scripts.delete_month_records --period 2026-10 --execute

    # Also delete October audit rows
    python -m scripts.delete_month_records --period 2026-10 --execute --include-audit
"""

import argparse
import sys
from datetime import date, datetime
from typing import Any, Dict, List, Sequence, Tuple

from pipelines.loading.loader import create_psycopg_connection


def month_window(period: str) -> Tuple[date, date]:
    """Return the half-open [start, end) window for a YYYY-MM period."""
    try:
        start = datetime.strptime(period, "%Y-%m").date().replace(day=1)
    except ValueError as error:
        raise ValueError("period must be formatted as YYYY-MM") from error

    if start.month == 12:
        end = date(start.year + 1, 1, 1)
    else:
        end = date(start.year, start.month + 1, 1)
    return start, end


def _count(cursor: Any, query: str, parameters: Sequence[Any] = ()) -> int:
    cursor.execute(query, parameters)
    row = cursor.fetchone()
    return int(row[0]) if row else 0


def find_period_batch_ids(
    cursor: Any,
    period: str,
    start: date,
    end: date,
) -> List[Any]:
    """Find batches that belong to the exact monthly window or its facts."""
    cursor.execute(
        """
        SELECT DISTINCT batch_id
        FROM etl.transformation_runs
        WHERE batch_start = %s AND batch_end_exclusive = %s
        UNION
        SELECT DISTINCT batch_id
        FROM etl.fact_assessment
        WHERE assessment_month = %s
        UNION
        SELECT DISTINCT batch_id
        FROM etl.fact_supplement
        WHERE supplement_month = %s
        UNION
        SELECT DISTINCT batch_id
        FROM etl.fact_health_trends
        WHERE assessment_month = %s
        """,
        (start, end, period, period, period),
    )
    return sorted(row[0] for row in cursor.fetchall())


def collect_counts(
    cursor: Any,
    period: str,
    batch_ids: Sequence[Any],
    include_audit: bool,
) -> Dict[str, int]:
    """Count only the rows the script is allowed to delete."""
    counts = {
        "etl.fact_assessment": _count(
            cursor,
            "SELECT COUNT(*) FROM etl.fact_assessment WHERE assessment_month = %s",
            (period,),
        ),
        "etl.fact_supplement": _count(
            cursor,
            "SELECT COUNT(*) FROM etl.fact_supplement WHERE supplement_month = %s",
            (period,),
        ),
        "etl.fact_health_trends": _count(
            cursor,
            "SELECT COUNT(*) FROM etl.fact_health_trends WHERE assessment_month = %s",
            (period,),
        ),
        "etl.dim_child": (
            _count(
                cursor,
                "SELECT COUNT(*) FROM etl.dim_child WHERE batch_id = ANY(%s)",
                (list(batch_ids),),
            )
            if batch_ids
            else 0
        ),
    }

    if include_audit:
        counts["etl.transformation_profiles"] = (
            _count(
                cursor,
                "SELECT COUNT(*) FROM etl.transformation_profiles "
                "WHERE batch_id = ANY(%s)",
                (list(batch_ids),),
            )
            if batch_ids
            else 0
        )
        counts["etl.transformation_quarantine"] = (
            _count(
                cursor,
                "SELECT COUNT(*) FROM etl.transformation_quarantine "
                "WHERE batch_id = ANY(%s)",
                (list(batch_ids),),
            )
            if batch_ids
            else 0
        )
        counts["etl.transformation_runs"] = (
            _count(
                cursor,
                "SELECT COUNT(*) FROM etl.transformation_runs "
                "WHERE batch_id = ANY(%s)",
                (list(batch_ids),),
            )
            if batch_ids
            else 0
        )
    return counts


def build_deletes(
    period: str,
    batch_ids: Sequence[Any],
    include_audit: bool,
) -> List[Tuple[str, str, Sequence[Any]]]:
    """Return delete statements in dependency-safe order."""
    deletes: List[Tuple[str, str, Sequence[Any]]] = [
        (
            "etl.fact_health_trends",
            "DELETE FROM etl.fact_health_trends WHERE assessment_month = %s",
            (period,),
        ),
        (
            "etl.fact_assessment",
            "DELETE FROM etl.fact_assessment WHERE assessment_month = %s",
            (period,),
        ),
        (
            "etl.fact_supplement",
            "DELETE FROM etl.fact_supplement WHERE supplement_month = %s",
            (period,),
        ),
    ]

    if batch_ids:
        deletes.append(
            (
                "etl.dim_child",
                "DELETE FROM etl.dim_child WHERE batch_id = ANY(%s)",
                (list(batch_ids),),
            )
        )

    if include_audit and batch_ids:
        deletes.extend(
            [
                (
                    "etl.transformation_profiles",
                    "DELETE FROM etl.transformation_profiles "
                    "WHERE batch_id = ANY(%s)",
                    (list(batch_ids),),
                ),
                (
                    "etl.transformation_quarantine",
                    "DELETE FROM etl.transformation_quarantine "
                    "WHERE batch_id = ANY(%s)",
                    (list(batch_ids),),
                ),
                (
                    "etl.transformation_runs",
                    "DELETE FROM etl.transformation_runs "
                    "WHERE batch_id = ANY(%s)",
                    (list(batch_ids),),
                ),
            ]
        )
    return deletes


def delete_period(
    period: str,
    execute: bool = False,
    include_audit: bool = False,
) -> Dict[str, int]:
    """Delete or preview one month; return per-table counts."""
    start, end = month_window(period)
    connection = create_psycopg_connection()
    deleted: Dict[str, int] = {}

    try:
        with connection:
            with connection.cursor() as cursor:
                batch_ids = find_period_batch_ids(cursor, period, start, end)
                counts = collect_counts(cursor, period, batch_ids, include_audit)

                print(f"Period: {period}")
                print(f"Window: [{start.isoformat()}, {end.isoformat()})")
                print(f"Matching batches: {len(batch_ids)}")
                for batch_id in batch_ids:
                    print(f"  {batch_id}")
                print("Rows matched:")
                for table_name, count in counts.items():
                    print(f"  {table_name}: {count}")

                deletes = build_deletes(period, batch_ids, include_audit)
                if not execute:
                    print(
                        "\nDry run only. Re-run with --execute to delete "
                        "the rows above."
                    )
                    return counts

                print("\nDeleting in one transaction...")
                for table_name, statement, parameters in deletes:
                    cursor.execute(statement, parameters)
                    deleted[table_name] = cursor.rowcount
                    print(f"  {table_name}: {cursor.rowcount} deleted")

            # Leaving the connection context commits the transaction.
        print(
            f"\nCommitted deletion for {period}. "
            "You can now rerun the ETL for this month."
        )
        return deleted
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Delete only one month of ETL target records so the month can be "
            "reloaded. Dry run unless --execute is supplied."
        )
    )
    parser.add_argument(
        "--period",
        required=True,
        help="Monthly period in YYYY-MM format, for example 2026-10",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Actually delete and commit. Without this the script only counts.",
    )
    parser.add_argument(
        "--include-audit",
        action="store_true",
        help=(
            "Also delete the period's transformation runs, profiles, and "
            "quarantine rows. This removes audit history and is irreversible."
        ),
    )
    args = parser.parse_args()

    try:
        delete_period(
            args.period,
            execute=args.execute,
            include_audit=args.include_audit,
        )
    except (RuntimeError, ValueError) as error:
        print(f"Deletion failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
