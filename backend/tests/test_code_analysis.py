
import unittest

from app.models.code_issue import (
    CodeIssue,
    IssueSummary,
    RepositoryScanResult,
)


class TestCodeIssueModels(unittest.TestCase):

    def create_issue(
        self,
        issue_id,
        severity,
        category,
    ):
        return CodeIssue(
            issue_id=issue_id,
            repository_name="test-repository",
            file_path="example.py",
            line_number=10,
            rule_id="TEST001",
            title="Test issue",
            message="Example scanner finding",
            category=category,
            severity=severity,
            scanner="ruff",
        )

    def test_issue_summary(self):
        issues = [
            self.create_issue("1", "high", "security"),
            self.create_issue("2", "medium", "error"),
            self.create_issue("3", "low", "quality"),
            self.create_issue("4", "low", "quality"),
        ]

        summary = IssueSummary.from_issues(issues)

        self.assertEqual(summary.total, 4)
        self.assertEqual(summary.high, 1)
        self.assertEqual(summary.medium, 1)
        self.assertEqual(summary.low, 2)

        self.assertEqual(summary.security, 1)
        self.assertEqual(summary.error, 1)
        self.assertEqual(summary.quality, 2)

    def test_empty_summary(self):
        summary = IssueSummary.from_issues([])

        self.assertEqual(summary.total, 0)
        self.assertEqual(summary.high, 0)
        self.assertEqual(summary.medium, 0)
        self.assertEqual(summary.low, 0)

    def test_default_scan_status(self):
        result = RepositoryScanResult(
            repository_name="test-repository",
            scan_id="scan-001",
        )

        self.assertEqual(result.status, "pending")
        self.assertEqual(result.summary.total, 0)
        self.assertEqual(result.issues, [])

    def test_invalid_line_number(self):
        with self.assertRaises(ValueError):
            CodeIssue(
                issue_id="invalid",
                repository_name="test-repository",
                file_path="example.py",
                line_number=0,
                rule_id="TEST001",
                title="Invalid issue",
                message="Invalid line number",
                category="error",
                severity="medium",
                scanner="ruff",
            )

    def test_invalid_severity(self):
        with self.assertRaises(ValueError):
            self.create_issue(
                "invalid",
                "invalid-severity",
                "error",
            )

    def test_independent_scan_defaults(self):
        first = RepositoryScanResult(
            repository_name="first",
            scan_id="scan-001",
        )

        second = RepositoryScanResult(
            repository_name="second",
            scan_id="scan-002",
        )

        first.warnings.append("Test warning")

        self.assertEqual(second.warnings, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
