import csv
import json
import os
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence
from urllib.parse import urlsplit

from pipelines.transformation.health_trends import TransformationResult


BUSINESS_FILES = (
    "dim_child",
    "fact_assessment",
    "fact_supplement",
    "fact_health_trends",
)
AUDIT_FILES = ("profiles", "quarantine_records")
ALL_HANDOFF_FILES = BUSINESS_FILES + AUDIT_FILES + ("validations", "run_summary")
CODE_VERSION = os.getenv("WEIGHTOGO_CODE_VERSION", "git-unversioned")


@dataclass
class LoadResult:
    load_run_id: str
    run_id: str
    batch_id: str
    status: str
    records_received: Dict[str, int] = field(default_factory=dict)
    records_inserted: Dict[str, int] = field(default_factory=dict)
    records_rejected: Dict[str, int] = field(default_factory=dict)
    validation_results: Dict[str, Any] = field(default_factory=dict)
    error_code: Optional[str] = None
    error_summary: Optional[str] = None
    handoff_location: Optional[str] = None
    load_start_ts: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    load_end_ts: Optional[str] = None


class LoadValidationError(RuntimeError):
    pass


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_project_env() -> None:
    env_file = Path(__file__).resolve().parents[2] / ".env"
    if not env_file.is_file():
        return

    for line in env_file.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if name and value:
            os.environ.setdefault(name, value)


def _parse_iso_date(value: Any) -> date:
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value).strip())


def create_psycopg_connection(dsn: Optional[str] = None, timeout: int = 10):
    _load_project_env()
    connection_string = dsn or os.getenv("SUPABASE_DB_URL") or os.getenv("DATABASE_URL")
    if not connection_string:
        raise LoadValidationError(
            "No PostgreSQL connection configured; set SUPABASE_DB_URL or DATABASE_URL"
        )
    try:
        parsed_dsn = urlsplit(connection_string)
        port = parsed_dsn.port
    except ValueError as error:
        raise LoadValidationError(
            "The PostgreSQL URL is malformed; check its host and numeric port"
        ) from error
    if (
        parsed_dsn.scheme not in ("postgres", "postgresql")
        or not parsed_dsn.hostname
        or port is None
        or not parsed_dsn.username
        or parsed_dsn.password is None
        or not parsed_dsn.path.strip("/")
    ):
        raise LoadValidationError(
            "The PostgreSQL URL is incomplete; use the full Supabase database "
            "connection string with username, password, host, port, and database"
        )
    try:
        import psycopg
    except ImportError:
        try:
            import psycopg2 as psycopg
        except ImportError as error:
            raise LoadValidationError(
                "A PostgreSQL driver is required (psycopg or psycopg2)"
            ) from error

    kwargs: Dict[str, Any] = {"connect_timeout": timeout}
    if "sslmode=" not in connection_string:
        kwargs["sslmode"] = "require"
    try:
        connection = psycopg.connect(connection_string, **kwargs)
        if hasattr(connection, "prepare_threshold"):
            connection.prepare_threshold = None
        return connection
    except psycopg.OperationalError as error:
        raise LoadValidationError(
            "Could not connect to PostgreSQL; verify the Supabase hostname, "
            "port, network access, and credentials"
        ) from error


def _json_value(value: Any) -> str:
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return json.dumps(value)
        return json.dumps(parsed)
    return json.dumps(value, ensure_ascii=False, default=str)


def _read_csv(path: Path) -> tuple[List[Dict[str, str]], List[str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if not reader.fieldnames:
            raise LoadValidationError(f"Missing CSV header: {path}")
        return list(reader), list(reader.fieldnames)


def write_load_log(load: LoadResult, path: Path) -> None:
    """Append a sanitized load-attempt record to a structured JSON Lines log."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = asdict(load)
    with path.open("a", encoding="utf-8") as log_file:
        log_file.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")


def load_handoff(output_directory: Path) -> TransformationResult:
    """Read a complete Stage 2 CSV handoff into a TransformationResult."""
    directory = Path(output_directory)
    missing = [name for name in ALL_HANDOFF_FILES if not (directory / f"{name}.csv").is_file()]
    if missing:
        raise LoadValidationError(
            "Incomplete transformation handoff; missing: " + ", ".join(missing)
        )

    summary_rows, _ = _read_csv(directory / "run_summary.csv")
    if len(summary_rows) != 1:
        raise LoadValidationError("run_summary.csv must contain exactly one run")
    summary = summary_rows[0]

    result = TransformationResult(
        run_id=summary["run_id"].strip(),
        batch_id=summary["batch_id"].strip(),
        parent_extraction_run_id=summary["parent_extraction_run_id"].strip(),
        batch_start=summary["batch_start"].strip(),
        batch_end=summary["batch_end_exclusive"].strip(),
        started_at_utc=summary["started_at_utc"].strip(),
        ended_at_utc=summary.get("ended_at_utc", "").strip() or None,
        status=summary["status"].strip(),
    )
    result.metrics = json.loads(summary["metrics"]) if summary.get("metrics") else {}
    result.rules_applied = (
        json.loads(summary["rules_applied"]) if summary.get("rules_applied") else {}
    )

    for name in (
        "dim_child",
        "fact_assessment",
        "fact_supplement",
        "fact_health_trends",
        "profiles",
        "quarantine_records",
        "validations",
    ):
        rows, _ = _read_csv(directory / f"{name}.csv")
        for row in rows:
            for key in (
                "metrics",
                "rules_applied",
                "source_record",
                "sample_values",
            ):
                if key in row and row[key]:
                    try:
                        row[key] = json.loads(row[key])
                    except json.JSONDecodeError:
                        pass
            if name == "validations" and "passed" in row:
                row["passed"] = str(row["passed"]).upper() == "TRUE"
        setattr(result, name, rows)
    return result


class TargetLoader:
    """Transactional, batch-scoped Stage 3 PostgreSQL loader."""

    def __init__(self, connection: Optional[Any] = None, dsn: Optional[str] = None):
        self.connection = connection
        self.dsn = dsn

    def _connect(self):
        if self.connection is None:
            self.connection = create_psycopg_connection(self.dsn)
        return self.connection

    def _cursor(self):
        return self._connect().cursor()

    def load(
        self,
        result: TransformationResult,
        handoff_location: Optional[str] = None,
    ) -> LoadResult:
        load_id = f"LOAD_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%SZ')}_{uuid.uuid4().hex[:8]}"
        load = LoadResult(
            load_run_id=load_id,
            run_id=result.run_id,
            batch_id=result.batch_id,
            status="FAILED",
            handoff_location=handoff_location,
        )

        try:
            self._validate_handoff(result)
        except Exception as error:
            load.status = "ROLLED_BACK"
            load.error_code = error.__class__.__name__
            load.error_summary = str(error)
            load.load_end_ts = _utc_now()
            return load

        for name, rows in (
            ("dim_child", result.dim_child),
            ("fact_assessment", result.fact_assessment),
            ("fact_supplement", result.fact_supplement),
            ("fact_health_trends", result.fact_health_trends),
            ("profiles", result.profiles),
            ("quarantine_records", result.quarantine_records),
        ):
            load.records_received[name] = len(rows)
        load.records_rejected["transformation_quarantine"] = len(
            result.quarantine_records
        )

        connection = self._connect()
        cursor = None
        try:
            cursor = connection.cursor()
            self._pre_load_database_checks(cursor, result)
            self._insert_load_run_start(cursor, result, load, handoff_location)
            self._insert_or_update_run(cursor, result)

            if result.status == "APPROVED":
                self._replace_operational_batch(cursor, result)

            self._replace_profiles(cursor, result)
            self._replace_quarantine(cursor, result)

            post_checks = self._post_load_checks(cursor, result)
            failed = [
                name for name, passed in post_checks.items() if not passed
            ]
            load.validation_results = post_checks
            if failed:
                raise LoadValidationError(
                    "Critical post-load check failed: " + ", ".join(failed)
                )

            load.status = "COMMITTED" if result.status == "APPROVED" else "AUDIT_ONLY"
            load.records_inserted = self._get_insert_counts(cursor, result)
            load.load_end_ts = _utc_now()
            self._mark_load_run_completed(cursor, load)
            connection.commit()
        except Exception as error:
            try:
                connection.rollback()
            except Exception:
                pass
            load.status = "ROLLED_BACK"
            load.error_code = getattr(error, "pgcode", None) or error.__class__.__name__
            load.error_summary = str(error)
            load.load_end_ts = _utc_now()
            try:
                with connection.cursor() as recovery_cursor:
                    self._record_load_failure(recovery_cursor, load)
                    connection.commit()
            except Exception:
                pass
        finally:
            load.load_end_ts = _utc_now()
            if cursor is not None:
                try:
                    cursor.close()
                except Exception:
                    pass
            log_path = os.getenv("WEIGHTOGO_LOAD_LOG")
            if log_path:
                try:
                    write_load_log(load, Path(log_path))
                except Exception as error:
                    if load.status == "COMMITTED":
                        load.status = "UNKNOWN"
                    load.error_code = "LOAD_LOG_ERROR"
                    load.error_summary = str(error)
        return load

    def load_handoff(
        self,
        output_directory: Path,
    ) -> LoadResult:
        directory = Path(output_directory)
        return self.load(load_handoff(directory), str(directory))

    def _validate_handoff(self, result: TransformationResult) -> None:
        required = (
            "run_id",
            "batch_id",
            "parent_extraction_run_id",
            "batch_start",
            "batch_end",
        )
        if any(not getattr(result, name, None) for name in required):
            raise LoadValidationError("Handoff identity or window is incomplete")
        if result.status not in ("APPROVED", "MANUAL_REVIEW", "REJECTED", "FAILED"):
            raise LoadValidationError("Unsupported transformation status")
        if result.status == "APPROVED" and not result.ended_at_utc:
            raise LoadValidationError("Approved handoff has no completion timestamp")
        if result.status == "APPROVED":
            failed_critical = any(
                item.get("severity") == "CRITICAL" and not item.get("passed")
                for item in result.validations
            )
            if failed_critical:
                raise LoadValidationError("Approved handoff contains a failed critical check")

        batch_start = _parse_iso_date(result.batch_start)
        batch_end = _parse_iso_date(result.batch_end)
        if batch_start >= batch_end:
            raise LoadValidationError("Handoff window is invalid")

        uuid.UUID(str(result.run_id))
        uuid.UUID(str(result.batch_id))

        for name, rows, key in (
            ("dim_child", result.dim_child, "child_key"),
            ("fact_assessment", result.fact_assessment, "assessment_id"),
            ("fact_supplement", result.fact_supplement, "supplement_id"),
            (
                "fact_health_trends",
                result.fact_health_trends,
                lambda row: (
                    row["barangay_name"],
                    row["assessment_month"],
                    row["indicator"],
                    row["nutritional_status"],
                ),
            ),
        ):
            keys = [key(row) if callable(key) else row.get(key) for row in rows]
            if len(keys) != len(set(keys)):
                raise LoadValidationError(f"Duplicate match keys in {name}")

        known_child_keys = {row["child_key"] for row in result.dim_child}
        for row in result.fact_assessment:
            if row["batch_id"] != result.batch_id or row["run_id"] != result.run_id:
                raise LoadValidationError("Assessment run/batch identity mismatch")
            if row["child_key"] not in known_child_keys:
                raise LoadValidationError("Assessment references an unknown child")
            measured = _parse_iso_date(row["date_measured"])
            if measured < batch_start or measured >= batch_end:
                raise LoadValidationError("Assessment date is outside the batch window")
        for row in result.fact_supplement:
            if row["batch_id"] != result.batch_id or row["run_id"] != result.run_id:
                raise LoadValidationError("Supplement run/batch identity mismatch")
            if row["child_key"] not in known_child_keys:
                raise LoadValidationError("Supplement references an unknown child")
            administered = _parse_iso_date(row["date_administered"])
            if administered < batch_start or administered >= batch_end:
                raise LoadValidationError("Supplement date is outside the batch window")

        for row in result.profiles + result.quarantine_records:
            if row["run_id"] != result.run_id or row["batch_id"] != result.batch_id:
                raise LoadValidationError("Audit run/batch identity mismatch")

    def _pre_load_database_checks(
        self,
        cursor: Any,
        result: TransformationResult,
    ) -> None:
        """Verify the deployed contract, storage availability, and retry state."""
        cursor.execute(
            """
            SELECT COUNT(*)
            FROM information_schema.tables
            WHERE table_schema = 'etl'
              AND table_name = ANY(%s)
            """,
            (
                [
                    "transformation_runs",
                    "dim_child",
                    "fact_assessment",
                    "fact_supplement",
                    "fact_health_trends",
                    "transformation_profiles",
                    "transformation_quarantine",
                    "load_runs",
                ],
            ),
        )
        deployed_table_count = cursor.fetchone()[0]
        if deployed_table_count != 8:
            raise LoadValidationError(
                "Target schema contract is incomplete; apply transformation_schema.sql"
            )

        cursor.execute("SELECT pg_database_size(current_database())")
        database_size = cursor.fetchone()[0]
        if database_size is None or int(database_size) <= 0:
            raise LoadValidationError("Target storage availability check failed")

        cursor.execute(
            """
            SELECT COUNT(*)
            FROM etl.load_runs
            WHERE batch_id = %s AND status = 'COMMITTED'
            """,
            (result.batch_id,),
        )
        prior_commit_count = cursor.fetchone()[0]
        if prior_commit_count > 0:
            # Window replacement makes a prior commit safe to replay.
            return

    def _insert_load_run_start(
        self,
        cursor: Any,
        result: TransformationResult,
        load: LoadResult,
        handoff_location: Optional[str],
    ) -> None:
        cursor.execute(
            """
            INSERT INTO etl.load_runs (
                load_run_id, run_id, batch_id, parent_extraction_run_id,
                batch_start, batch_end_exclusive, status, records_received,
                records_inserted, records_rejected, validation_results,
                error_code, error_summary, handoff_location, code_version,
                load_start_ts, load_end_ts
            ) VALUES (
                %s, %s, %s, %s, %s, %s, 'STARTED',
                %s::jsonb, '{}'::jsonb, %s::jsonb, '{}'::jsonb,
                NULL, NULL, %s, %s, %s, NULL
            )
            ON CONFLICT (load_run_id) DO UPDATE SET
                status = 'STARTED',
                records_received = EXCLUDED.records_received,
                records_rejected = EXCLUDED.records_rejected,
                handoff_location = EXCLUDED.handoff_location,
                code_version = EXCLUDED.code_version,
                load_start_ts = EXCLUDED.load_start_ts,
                load_end_ts = NULL
            """,
            (
                load.load_run_id,
                result.run_id,
                result.batch_id,
                result.parent_extraction_run_id,
                result.batch_start,
                result.batch_end,
                _json_value(load.records_received),
                _json_value(load.records_rejected),
                handoff_location,
                os.getenv("WEIGHTOGO_CODE_VERSION", CODE_VERSION),
                load.load_start_ts,
            ),
        )

    def _mark_load_run_completed(
        self,
        cursor: Any,
        load: LoadResult,
    ) -> None:
        cursor.execute(
            """
            UPDATE etl.load_runs
            SET status = %s,
                records_inserted = %s::jsonb,
                records_rejected = %s::jsonb,
                validation_results = %s::jsonb,
                error_code = %s,
                error_summary = %s,
                load_end_ts = %s
            WHERE load_run_id = %s
            """,
            (
                load.status,
                _json_value(load.records_inserted),
                _json_value(load.records_rejected),
                _json_value(load.validation_results),
                load.error_code,
                load.error_summary,
                load.load_end_ts,
                load.load_run_id,
            ),
        )

    def _record_load_failure(
        self,
        cursor: Any,
        load: LoadResult,
    ) -> None:
        cursor.execute(
            """
            INSERT INTO etl.load_runs (
                load_run_id, run_id, batch_id, status,
                records_received, records_inserted, records_rejected,
                validation_results, error_code, error_summary,
                handoff_location, code_version, load_start_ts, load_end_ts
            ) VALUES (
                %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb,
                %s::jsonb, %s, %s, %s, %s, %s, %s
            )
            ON CONFLICT (load_run_id) DO UPDATE SET
                status = EXCLUDED.status,
                records_received = EXCLUDED.records_received,
                records_inserted = EXCLUDED.records_inserted,
                records_rejected = EXCLUDED.records_rejected,
                validation_results = EXCLUDED.validation_results,
                error_code = EXCLUDED.error_code,
                error_summary = EXCLUDED.error_summary,
                load_end_ts = EXCLUDED.load_end_ts
            """,
            (
                load.load_run_id,
                load.run_id,
                load.batch_id,
                load.status,
                _json_value(load.records_received),
                _json_value(load.records_inserted),
                _json_value(load.records_rejected),
                _json_value(load.validation_results),
                load.error_code,
                load.error_summary,
                load.handoff_location,
                os.getenv("WEIGHTOGO_CODE_VERSION", CODE_VERSION),
                load.load_start_ts,
                load.load_end_ts,
            ),
        )

    def _insert_or_update_run(self, cursor: Any, result: TransformationResult) -> None:
        cursor.execute(
            """
            SELECT batch_id, parent_extraction_run_id,
                   batch_start, batch_end_exclusive
            FROM etl.transformation_runs
            WHERE run_id = %s
            """,
            (result.run_id,),
        )
        existing = cursor.fetchone()
        if isinstance(existing, (tuple, list)) and len(existing) >= 4:
            existing_identity = (
                str(existing[0]),
                str(existing[1]),
                str(existing[2]),
                str(existing[3]),
            )
            handed_off_identity = (
                str(result.batch_id),
                str(result.parent_extraction_run_id),
                str(result.batch_start),
                str(result.batch_end),
            )
            if existing_identity != handed_off_identity:
                raise LoadValidationError(
                    "Retry run_id points to a different batch or extraction identity"
                )
        cursor.execute(
            """
            INSERT INTO etl.transformation_runs (
                run_id, batch_id, parent_extraction_run_id, batch_start,
                batch_end_exclusive, started_at_utc, ended_at_utc, status,
                metrics, rules_applied, validations
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s,
                %s::jsonb, %s::jsonb, %s::jsonb
            )
            ON CONFLICT (run_id) DO UPDATE SET
                batch_id = EXCLUDED.batch_id,
                parent_extraction_run_id = EXCLUDED.parent_extraction_run_id,
                batch_start = EXCLUDED.batch_start,
                batch_end_exclusive = EXCLUDED.batch_end_exclusive,
                started_at_utc = EXCLUDED.started_at_utc,
                ended_at_utc = EXCLUDED.ended_at_utc,
                status = EXCLUDED.status,
                metrics = EXCLUDED.metrics,
                rules_applied = EXCLUDED.rules_applied,
                validations = EXCLUDED.validations
            """,
            (
                result.run_id,
                result.batch_id,
                result.parent_extraction_run_id,
                result.batch_start,
                result.batch_end,
                result.started_at_utc,
                result.ended_at_utc,
                result.status,
                _json_value(result.metrics),
                _json_value(result.rules_applied),
                _json_value(result.validations),
            ),
        )

    def _replace_operational_batch(self, cursor: Any, result: TransformationResult) -> None:
        cursor.execute(
            """
            SELECT DISTINCT batch_id
            FROM etl.transformation_runs
            WHERE batch_start = %s AND batch_end_exclusive = %s
            """,
            (result.batch_start, result.batch_end),
        )
        window_batch_ids = {
            uuid.UUID(str(row[0])) for row in cursor.fetchall()
        }
        window_batch_ids.add(uuid.UUID(str(result.batch_id)))
        window_batch_ids = sorted(window_batch_ids)

        cursor.execute(
            "DELETE FROM etl.fact_assessment WHERE batch_id = ANY(%s)",
            (window_batch_ids,),
        )
        cursor.execute(
            "DELETE FROM etl.fact_supplement WHERE batch_id = ANY(%s)",
            (window_batch_ids,),
        )
        cursor.execute(
            "DELETE FROM etl.fact_health_trends WHERE batch_id = ANY(%s)",
            (window_batch_ids,),
        )
        cursor.execute(
            "DELETE FROM etl.dim_child WHERE batch_id = ANY(%s)",
            (window_batch_ids,),
        )

        if result.dim_child:
            cursor.executemany(
                """
                INSERT INTO etl.dim_child (
                    batch_id, run_id, child_key, source_child_id, date_of_birth,
                    barangay_name, purok_name, gender, is_ip, source_status
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [
                    (
                        row["batch_id"], row["run_id"], row["child_key"],
                        row["source_child_id"], row["date_of_birth"],
                        row["barangay_name"], row["purok_name"], row["gender"],
                        row["is_ip"], row["source_status"],
                    )
                    for row in result.dim_child
                ],
            )
        if result.fact_assessment:
            cursor.executemany(
                """
                INSERT INTO etl.fact_assessment (
                    batch_id, run_id, assessment_id, child_key, date_measured,
                    assessment_month, age_months, weight_kg, height_cm,
                    wfa_status, hfa_status, wfl_h_status
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [
                    (
                        row["batch_id"], row["run_id"], row["assessment_id"],
                        row["child_key"], row["date_measured"],
                        row["assessment_month"], row["age_months"],
                        row["weight_kg"], row["height_cm"], row["wfa_status"],
                        row["hfa_status"], row["wfl_h_status"],
                    )
                    for row in result.fact_assessment
                ],
            )
        if result.fact_supplement:
            cursor.executemany(
                """
                INSERT INTO etl.fact_supplement (
                    batch_id, run_id, supplement_id, child_key,
                    date_administered, supplement_month, supplement_type,
                    dose_order, age_months
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [
                    (
                        row["batch_id"], row["run_id"], row["supplement_id"],
                        row["child_key"], row["date_administered"],
                        row["supplement_month"], row["supplement_type"],
                        row["dose_order"], row["age_months"],
                    )
                    for row in result.fact_supplement
                ],
            )
        if result.fact_health_trends:
            cursor.executemany(
                """
                INSERT INTO etl.fact_health_trends (
                    batch_id, run_id, barangay_name, assessment_month,
                    indicator, nutritional_status, total_count
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                [
                    (
                        row["batch_id"], row["run_id"], row["barangay_name"],
                        row["assessment_month"], row["indicator"],
                        row["nutritional_status"], row["total_count"],
                    )
                    for row in result.fact_health_trends
                ],
            )

    def _replace_profiles(self, cursor: Any, result: TransformationResult) -> None:
        cursor.execute(
            "DELETE FROM etl.transformation_profiles WHERE run_id = %s",
            (result.run_id,),
        )
        if result.profiles:
            cursor.executemany(
                """
                INSERT INTO etl.transformation_profiles (
                    run_id, batch_id, table_name, column_name, issue_type,
                    sample_values, affected_records, input_records,
                    affected_percentage, planned_treatment, rule_id
                ) VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s)
                """,
                [
                    (
                        row["run_id"], row["batch_id"], row["table_name"],
                        row["column_name"], row["issue_type"],
                        _json_value(row.get("sample_values", [])),
                        row["affected_records"], row["input_records"],
                        row["affected_percentage"], row["planned_treatment"],
                        row["rule_id"],
                    )
                    for row in result.profiles
                ],
            )

    def _replace_quarantine(self, cursor: Any, result: TransformationResult) -> None:
        cursor.execute(
            "DELETE FROM etl.transformation_quarantine WHERE run_id = %s",
            (result.run_id,),
        )
        if result.quarantine_records:
            cursor.executemany(
                """
                INSERT INTO etl.transformation_quarantine (
                    run_id, batch_id, parent_extraction_run_id, table_name,
                    source_record_id, rule_id, reason, source_record,
                    rejected_at_utc
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                """,
                [
                    (
                        row["run_id"], row["batch_id"],
                        row["parent_extraction_run_id"], row["table_name"],
                        row["source_record_id"], row["rule_id"], row["reason"],
                        _json_value(row["source_record"]), row["rejected_at_utc"],
                    )
                    for row in result.quarantine_records
                ],
            )

    def _post_load_checks(
        self,
        cursor: Any,
        result: TransformationResult,
    ) -> Dict[str, bool]:
        checks: Dict[str, bool] = {}
        if result.status != "APPROVED":
            checks["audit_only_run"] = True
            return checks

        expected = {
            "dim_child": len(result.dim_child),
            "fact_assessment": len(result.fact_assessment),
            "fact_supplement": len(result.fact_supplement),
            "fact_health_trends": len(result.fact_health_trends),
        }
        for table_name, count in expected.items():
            cursor.execute(
                f"SELECT COUNT(*) FROM etl.{table_name} "
                "WHERE batch_id = %s",
                (result.batch_id,),
            )
            actual = cursor.fetchone()[0]
            checks[f"record_reconciliation_{table_name}"] = actual == count

        cursor.execute(
            "SELECT COUNT(*) FROM etl.fact_assessment WHERE batch_id = %s",
            (result.batch_id,),
        )
        assessment_count = cursor.fetchone()[0]
        cursor.execute(
            "SELECT COALESCE(SUM(total_count), 0) FROM etl.fact_health_trends "
            "WHERE batch_id = %s",
            (result.batch_id,),
        )
        trend_count = cursor.fetchone()[0]
        checks["assessment_amount_reconciliation"] = trend_count == 3 * assessment_count

        cursor.execute(
            "SELECT COUNT(*) FROM etl.fact_assessment fa "
            "LEFT JOIN etl.dim_child dc "
            "ON dc.batch_id = fa.batch_id AND dc.child_key = fa.child_key "
            "WHERE fa.batch_id = %s AND dc.child_key IS NULL",
            (result.batch_id,),
        )
        checks["assessment_referential_integrity"] = cursor.fetchone()[0] == 0

        cursor.execute(
            "SELECT COUNT(*) FROM etl.fact_supplement fs "
            "LEFT JOIN etl.dim_child dc "
            "ON dc.batch_id = fs.batch_id AND dc.child_key = fs.child_key "
            "WHERE fs.batch_id = %s AND dc.child_key IS NULL",
            (result.batch_id,),
        )
        checks["supplement_referential_integrity"] = cursor.fetchone()[0] == 0

        cursor.execute(
            "SELECT COUNT(*) FROM etl.fact_supplement "
            "WHERE batch_id = %s",
            (result.batch_id,),
        )
        checks["supplement_count_reconciliation"] = (
            cursor.fetchone()[0] == len(result.fact_supplement)
        )

        cursor.execute(
            "SELECT COUNT(*) FROM etl.dim_child "
            "WHERE batch_id = %s AND run_id = %s",
            (result.batch_id, result.run_id),
        )
        checks["dimension_batch_identity"] = cursor.fetchone()[0] == len(result.dim_child)

        for check_name, duplicate_sql in (
            (
                "key_uniqueness_dim_child",
                "SELECT COUNT(*) FROM "
                "(SELECT child_key FROM etl.dim_child WHERE batch_id = %s "
                "GROUP BY child_key HAVING COUNT(*) > 1) duplicates",
            ),
            (
                "key_uniqueness_fact_assessment",
                "SELECT COUNT(*) FROM "
                "(SELECT assessment_id FROM etl.fact_assessment WHERE batch_id = %s "
                "GROUP BY assessment_id HAVING COUNT(*) > 1) duplicates",
            ),
            (
                "key_uniqueness_fact_supplement",
                "SELECT COUNT(*) FROM "
                "(SELECT supplement_id FROM etl.fact_supplement WHERE batch_id = %s "
                "GROUP BY supplement_id HAVING COUNT(*) > 1) duplicates",
            ),
            (
                "key_uniqueness_fact_health_trends",
                "SELECT COUNT(*) FROM "
                "(SELECT barangay_name, assessment_month, indicator, nutritional_status "
                "FROM etl.fact_health_trends WHERE batch_id = %s "
                "GROUP BY barangay_name, assessment_month, indicator, nutritional_status "
                "HAVING COUNT(*) > 1) duplicates",
            ),
        ):
            cursor.execute(duplicate_sql, (result.batch_id,))
            checks[check_name] = cursor.fetchone()[0] == 0
        return checks

    def _get_insert_counts(
        self,
        cursor: Any,
        result: TransformationResult,
    ) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        if result.status != "APPROVED":
            return counts
        for table_name in (
            "dim_child",
            "fact_assessment",
            "fact_supplement",
            "fact_health_trends",
        ):
            cursor.execute(
                f"SELECT COUNT(*) FROM etl.{table_name} WHERE batch_id = %s",
                (result.batch_id,),
            )
            counts[f"etl.{table_name}"] = cursor.fetchone()[0]
        return counts


def load_result(
    result: TransformationResult,
    connection: Optional[Any] = None,
    dsn: Optional[str] = None,
    handoff_location: Optional[str] = None,
) -> LoadResult:
    return TargetLoader(connection=connection, dsn=dsn).load(
        result,
        handoff_location=handoff_location,
    )


load_batch = load_result
load_transformation_result = load_result
