
import sqlite3

from contextlib import contextmanager
from pathlib import Path

from app.models.code_issue import RepositoryScanResult


class IssueStorageService:

    DEFAULT_DATABASE = (
        Path(__file__).resolve().parents[2]
        / "data"
        / "code_issues.sqlite3"
    )

    def __init__(
        self,
        database_path: str | Path | None = None,
    ):

        self.database_path = Path(
            database_path or self.DEFAULT_DATABASE
        )

        self.database_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self._initialize_database()

    @contextmanager
    def _connect(self):

        connection = sqlite3.connect(
            str(self.database_path),
            timeout=10,
        )

        connection.row_factory = sqlite3.Row

        try:
            yield connection
            connection.commit()

        except Exception:
            connection.rollback()
            raise

        finally:
            connection.close()

    def _initialize_database(self):

        with self._connect() as connection:

            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS repository_scans (
                    repository_name TEXT PRIMARY KEY,
                    scan_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    total_issues INTEGER NOT NULL DEFAULT 0,
                    scanned_at TEXT NOT NULL,
                    result_json TEXT NOT NULL
                )
                """
            )

    @staticmethod
    def _validate_repository_name(
        repository_name: str,
    ):

        if (
            not isinstance(repository_name, str)
            or not repository_name.strip()
            or len(repository_name) > 200
        ):
            raise ValueError(
                "Invalid repository name."
            )

    def save_scan(
        self,
        result: RepositoryScanResult,
    ) -> None:

        self._validate_repository_name(
            result.repository_name
        )

        payload = result.model_dump_json()

        with self._connect() as connection:

            connection.execute(
                """
                INSERT INTO repository_scans (
                    repository_name,
                    scan_id,
                    status,
                    total_issues,
                    scanned_at,
                    result_json
                )
                VALUES (?, ?, ?, ?, ?, ?)

                ON CONFLICT(repository_name)
                DO UPDATE SET
                    scan_id = excluded.scan_id,
                    status = excluded.status,
                    total_issues = excluded.total_issues,
                    scanned_at = excluded.scanned_at,
                    result_json = excluded.result_json
                """,
                (
                    result.repository_name,
                    result.scan_id,
                    result.status,
                    result.summary.total,
                    result.scanned_at.isoformat(),
                    payload,
                ),
            )

    def get_scan(
        self,
        repository_name: str,
    ) -> RepositoryScanResult | None:

        self._validate_repository_name(
            repository_name
        )

        with self._connect() as connection:

            row = connection.execute(
                """
                SELECT result_json
                FROM repository_scans
                WHERE repository_name = ?
                """,
                (repository_name,),
            ).fetchone()

        if row is None:
            return None

        return RepositoryScanResult.model_validate_json(
            row["result_json"]
        )

    def has_scan(
        self,
        repository_name: str,
    ) -> bool:

        self._validate_repository_name(
            repository_name
        )

        with self._connect() as connection:

            row = connection.execute(
                """
                SELECT 1
                FROM repository_scans
                WHERE repository_name = ?
                """,
                (repository_name,),
            ).fetchone()

        return row is not None

    def delete_scan(
        self,
        repository_name: str,
    ) -> bool:

        self._validate_repository_name(
            repository_name
        )

        with self._connect() as connection:

            cursor = connection.execute(
                """
                DELETE FROM repository_scans
                WHERE repository_name = ?
                """,
                (repository_name,),
            )

            return cursor.rowcount > 0

    
    def reserve_scan(
        self,
        result: RepositoryScanResult,
        replace: bool = False,
    ) -> bool:

        self._validate_repository_name(
            result.repository_name
        )

        if result.status != "pending":
            raise ValueError(
                "A new scan must have pending status."
            )

        with self._connect() as connection:

            connection.execute("BEGIN IMMEDIATE")

            existing = connection.execute(
                """
                SELECT status
                FROM repository_scans
                WHERE repository_name = ?
                """,
                (result.repository_name,),
            ).fetchone()

            if (
                existing is not None
                and existing["status"] in (
                    "pending",
                    "running",
                )
                and not replace
            ):
                return False

            connection.execute(
                """
                INSERT INTO repository_scans (
                    repository_name,
                    scan_id,
                    status,
                    total_issues,
                    scanned_at,
                    result_json
                )
                VALUES (?, ?, ?, ?, ?, ?)

                ON CONFLICT(repository_name)
                DO UPDATE SET
                    scan_id = excluded.scan_id,
                    status = excluded.status,
                    total_issues = excluded.total_issues,
                    scanned_at = excluded.scanned_at,
                    result_json = excluded.result_json
                """,
                (
                    result.repository_name,
                    result.scan_id,
                    result.status,
                    result.summary.total,
                    result.scanned_at.isoformat(),
                    result.model_dump_json(),
                ),
            )

            return True

    def update_scan_if_current(
        self,
        result: RepositoryScanResult,
    ) -> bool:

        self._validate_repository_name(
            result.repository_name
        )

        with self._connect() as connection:

            cursor = connection.execute(
                """
                UPDATE repository_scans
                SET
                    status = ?,
                    total_issues = ?,
                    scanned_at = ?,
                    result_json = ?
                WHERE repository_name = ?
                AND scan_id = ?
                AND status IN ('pending', 'running')
                """,
                (
                    result.status,
                    result.summary.total,
                    result.scanned_at.isoformat(),
                    result.model_dump_json(),
                    result.repository_name,
                    result.scan_id,
                ),
            )

            return cursor.rowcount > 0

