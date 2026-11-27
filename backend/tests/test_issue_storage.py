
import tempfile
import unittest

from pathlib import Path

from app.models.code_issue import (
    CodeIssue,
    IssueSummary,
    RepositoryScanResult,
)

from app.services.issue_storage_service import (
    IssueStorageService,
)


class TestIssueStorage(unittest.TestCase):

    def setUp(self):

        self.temporary_directory = (
            tempfile.TemporaryDirectory()
        )

        self.database_path = (
            Path(self.temporary_directory.name)
            / "test_issues.sqlite3"
        )

        self.storage = IssueStorageService(
            self.database_path
        )

    def tearDown(self):
        self.temporary_directory.cleanup()

    def create_result(
        self,
        repository_name="test-repository",
        scan_id="scan-001",
        status="completed",
        with_issue=True,
    ):

        issues = []

        if with_issue:

            issues.append(
                CodeIssue(
                    issue_id=f"{scan_id}-issue",
                    repository_name=repository_name,
                    file_path="example.py",
                    line_number=5,
                    rule_id="F821",
                    title="Undefined name",
                    message="Undefined name",
                    category="error",
                    severity="high",
                    confidence="high",
                    scanner="ruff",
                )
            )

        return RepositoryScanResult(
            repository_name=repository_name,
            scan_id=scan_id,
            status=status,
            issues=issues,
            summary=IssueSummary.from_issues(
                issues
            ),
        )

    def test_database_creation(self):

        self.assertTrue(
            self.database_path.exists()
        )

    def test_save_and_retrieve(self):

        result = self.create_result()

        self.storage.save_scan(result)

        retrieved = self.storage.get_scan(
            result.repository_name
        )

        self.assertEqual(
            retrieved.model_dump(),
            result.model_dump(),
        )

    def test_missing_repository(self):

        self.assertIsNone(
            self.storage.get_scan("missing")
        )

    def test_scan_exists(self):

        self.assertFalse(
            self.storage.has_scan("test-repository")
        )

        self.storage.save_scan(
            self.create_result()
        )

        self.assertTrue(
            self.storage.has_scan("test-repository")
        )

    def test_scan_replacement(self):

        first = self.create_result(
            scan_id="scan-001"
        )

        second = self.create_result(
            scan_id="scan-002",
            with_issue=False,
        )

        self.storage.save_scan(first)
        self.storage.save_scan(second)

        retrieved = self.storage.get_scan(
            "test-repository"
        )

        self.assertEqual(
            retrieved.scan_id,
            "scan-002",
        )

        self.assertEqual(
            retrieved.summary.total,
            0,
        )

    def test_repository_separation(self):

        self.storage.save_scan(
            self.create_result(
                repository_name="repo-one"
            )
        )

        self.storage.save_scan(
            self.create_result(
                repository_name="repo-two",
                scan_id="scan-002",
                with_issue=False,
            )
        )

        first = self.storage.get_scan("repo-one")
        second = self.storage.get_scan("repo-two")

        self.assertEqual(first.summary.total, 1)
        self.assertEqual(second.summary.total, 0)

    def test_delete_scan(self):

        self.storage.save_scan(
            self.create_result()
        )

        self.assertTrue(
            self.storage.delete_scan(
                "test-repository"
            )
        )

        self.assertIsNone(
            self.storage.get_scan(
                "test-repository"
            )
        )

    def test_delete_missing_scan(self):

        self.assertFalse(
            self.storage.delete_scan("missing")
        )

    def test_persistence_after_reinitialization(self):

        self.storage.save_scan(
            self.create_result()
        )

        reopened_storage = IssueStorageService(
            self.database_path
        )

        result = reopened_storage.get_scan(
            "test-repository"
        )

        self.assertEqual(
            result.summary.total,
            1,
        )

    def test_failed_scan_preserved(self):

        result = self.create_result(
            status="failed",
            with_issue=False,
        )

        self.storage.save_scan(result)

        retrieved = self.storage.get_scan(
            "test-repository"
        )

        self.assertEqual(
            retrieved.status,
            "failed",
        )

        self.assertEqual(
            retrieved.summary.total,
            0,
        )

    def test_sql_injection_resistance(self):

        malicious_name = (
            "repo'; DROP TABLE repository_scans; --"
        )

        self.storage.save_scan(
            self.create_result(
                repository_name=malicious_name
            )
        )

        self.assertTrue(
            self.storage.has_scan(malicious_name)
        )

        self.storage.save_scan(
            self.create_result(
                repository_name="normal-repo"
            )
        )

        self.assertTrue(
            self.storage.has_scan("normal-repo")
        )

    def test_invalid_repository_name(self):

        with self.assertRaises(ValueError):
            self.storage.get_scan("")

        with self.assertRaises(ValueError):
            self.storage.get_scan("   ")


if __name__ == "__main__":
    unittest.main(verbosity=2)
