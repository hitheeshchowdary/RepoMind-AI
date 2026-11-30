from app.services.repository_lifecycle_service import RepositoryLifecycleService

import logging
import threading
import uuid

from pathlib import Path

from app.models.code_issue import RepositoryScanResult

from app.services.code_analysis_service import (
    CodeAnalysisService,
)

from app.services.issue_storage_service import (
    IssueStorageService,
)


logger = logging.getLogger(__name__)


class ScanCoordinatorService:

    _scan_lock = threading.Lock()

    def __init__(self):

        self.storage = IssueStorageService()

    def reserve_scan(
        self,
        repository_name: str,
        replace: bool = False,
    ) -> RepositoryScanResult | None:

        with RepositoryLifecycleService.operation(repository_name):
            result = RepositoryScanResult(
                repository_name=repository_name,
                scan_id=uuid.uuid4().hex,
                status="pending",
            )

            reserved = self.storage.reserve_scan(
                result,
                replace=replace,
            )

            return result if reserved else None

    def run_scan(
        self,
        repository_name: str,
        repository_path: str | Path,
        scan_id: str,
    ) -> None:

        with RepositoryLifecycleService.operation(repository_name):
            # Limit scanner concurrency within this process.
            with self._scan_lock:

                try:

                    current = self.storage.get_scan(
                        repository_name
                    )

                    if (
                        current is None
                        or current.scan_id != scan_id
                        or current.status != "pending"
                    ):
                        return

                    running = current.model_copy(
                        update={"status": "running"}
                    )

                    if not self.storage.update_scan_if_current(
                        running
                    ):
                        return

                    scanner = CodeAnalysisService()

                    result = scanner.scan_repository(
                        repository_name=repository_name,
                        repository_path=repository_path,
                        scan_id=scan_id,
                    )

                    self.storage.update_scan_if_current(
                        result
                    )

                except Exception:

                    logger.error(
                        "Repository code scan failed."
                    )

                    failed = RepositoryScanResult(
                        repository_name=repository_name,
                        scan_id=scan_id,
                        status="failed",
                        warnings=[
                            "Code analysis could not be completed."
                        ],
                    )

                    try:

                        self.storage.update_scan_if_current(
                            failed
                        )

                    except Exception:

                        logger.error(
                            "Unable to persist failed scan status."
                        )
