
import tempfile
import unittest

from pathlib import Path

from app.models.code_issue import RepositoryScanResult

from app.services.issue_storage_service import (
    IssueStorageService,
)


class TestScanCoordination(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()

        self.storage = IssueStorageService(
            Path(self.temp.name) / "issues.sqlite3"
        )

    def tearDown(self):
        self.temp.cleanup()

    def create_scan(
        self,
        scan_id,
        status="pending",
    ):

        return RepositoryScanResult(
            repository_name="test-repo",
            scan_id=scan_id,
            status=status,
        )

    def test_reserve_new_scan(self):

        self.assertTrue(
            self.storage.reserve_scan(
                self.create_scan("scan-1")
            )
        )

    def test_duplicate_scan_blocked(self):

        self.storage.reserve_scan(
            self.create_scan("scan-1")
        )

        self.assertFalse(
            self.storage.reserve_scan(
                self.create_scan("scan-2")
            )
        )

    def test_current_scan_updated(self):

        self.storage.reserve_scan(
            self.create_scan("scan-1")
        )

        self.assertTrue(
            self.storage.update_scan_if_current(
                self.create_scan(
                    "scan-1",
                    "completed",
                )
            )
        )

        self.assertEqual(
            self.storage.get_scan(
                "test-repo"
            ).status,
            "completed",
        )

    def test_stale_scan_rejected(self):

        self.storage.reserve_scan(
            self.create_scan("scan-1")
        )

        self.storage.reserve_scan(
            self.create_scan("scan-2"),
            replace=True,
        )

        self.assertFalse(
            self.storage.update_scan_if_current(
                self.create_scan(
                    "scan-1",
                    "completed",
                )
            )
        )

        self.assertEqual(
            self.storage.get_scan(
                "test-repo"
            ).scan_id,
            "scan-2",
        )

    def test_deleted_scan_not_restored(self):

        self.storage.reserve_scan(
            self.create_scan("scan-1")
        )

        self.storage.delete_scan("test-repo")

        self.assertFalse(
            self.storage.update_scan_if_current(
                self.create_scan(
                    "scan-1",
                    "completed",
                )
            )
        )

        self.assertIsNone(
            self.storage.get_scan("test-repo")
        )

    def test_rescan_after_completion(self):

        self.storage.reserve_scan(
            self.create_scan("scan-1")
        )

        self.storage.update_scan_if_current(
            self.create_scan(
                "scan-1",
                "completed",
            )
        )

        self.assertTrue(
            self.storage.reserve_scan(
                self.create_scan("scan-2")
            )
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
