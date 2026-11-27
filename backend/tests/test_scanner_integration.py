
import tempfile
import unittest

from pathlib import Path

from app.services.code_analysis_service import (
    CodeAnalysisService,
)


class TestScannerIntegration(unittest.TestCase):

    def setUp(self):
        self.temporary_directory = (
            tempfile.TemporaryDirectory()
        )

        self.root = Path(
            self.temporary_directory.name
        )

        self.service = CodeAnalysisService()

    def tearDown(self):
        self.temporary_directory.cleanup()

    def write_file(self, filename, content):

        path = self.root / filename

        path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        path.write_text(
            content,
            encoding="utf-8",
        )

        return path

    def scan(self):

        return self.service.scan_repository(
            "scanner-test",
            self.root,
        )

    def test_unused_import(self):

        self.write_file(
            "unused.py",
            "import os\n",
        )

        result = self.scan()

        self.assertTrue(
            any(
                issue.rule_id == "F401"
                for issue in result.issues
            )
        )

    def test_undefined_variable(self):

        self.write_file(
            "undefined.py",
            "print(undefined_variable)\n",
        )

        result = self.scan()

        self.assertTrue(
            any(
                issue.rule_id == "F821"
                for issue in result.issues
            )
        )

    def test_hardcoded_password(self):

        self.write_file(
            "config.py",
            'password = "fake_test_password_123"\n',
        )

        result = self.scan()

        self.assertTrue(
            any(
                issue.rule_id == "B105"
                for issue in result.issues
            )
        )

        self.assertNotIn(
            "fake_test_password_123",
            result.model_dump_json(),
        )

    def test_syntax_error(self):

        self.write_file(
            "broken.py",
            "def broken(:\n    pass\n",
        )

        result = self.scan()

        self.assertTrue(
            any(
                issue.category == "syntax"
                for issue in result.issues
            )
        )

    def test_clean_repository(self):

        self.write_file(
            "clean.py",
            "def add(a, b):\n    return a + b\n",
        )

        result = self.scan()

        self.assertEqual(result.status, "completed")
        self.assertEqual(result.summary.total, 0)

        self.assertTrue(
            all(
                scanner.status == "completed"
                for scanner in result.scanners
            )
        )

    def test_repository_configuration_ignored(self):

        self.write_file(
            "ruff.toml",
            '[lint]\nignore = ["F401"]\n',
        )

        self.write_file(
            "example.py",
            "import os  # noqa: F401\n",
        )

        result = self.scan()

        self.assertTrue(
            any(
                issue.rule_id == "F401"
                for issue in result.issues
            )
        )

    def test_ignored_directory(self):

        self.write_file(
            ".venv/ignored.py",
            "print(undefined_variable)\n",
        )

        self.write_file(
            "clean.py",
            "value = 10\n",
        )

        result = self.scan()

        self.assertEqual(result.scanned_files, 1)

        self.assertFalse(
            any(
                ".venv" in issue.file_path
                for issue in result.issues
            )
        )

    def test_source_not_executed(self):

        marker = self.root / "executed.txt"

        self.write_file(
            "execution_test.py",
            (
                "from pathlib import Path\n"
                f"Path({str(marker)!r})"
                ".write_text('executed')\n"
            ),
        )

        result = self.scan()

        self.assertFalse(marker.exists())

        self.assertEqual(
            result.scanned_files,
            1,
        )

    def test_original_source_preserved(self):

        original = "import os\n"

        path = self.write_file(
            "original.py",
            original,
        )

        self.scan()

        self.assertEqual(
            path.read_text(encoding="utf-8"),
            original,
        )

    def test_file_size_limit(self):

        self.write_file(
            "oversized.py",
            "#" * (
                self.service.MAX_FILE_SIZE + 1
            ),
        )

        result = self.scan()

        self.assertEqual(result.scanned_files, 0)
        self.assertEqual(result.skipped_files, 1)
        self.assertEqual(result.status, "partial")

    def test_relative_file_path(self):

        self.write_file(
            "backend/services/example.py",
            "import os\n",
        )

        result = self.scan()

        self.assertTrue(
            any(
                issue.file_path
                == "backend/services/example.py"
                for issue in result.issues
            )
        )

    def test_missing_repository(self):

        result = self.service.scan_repository(
            "missing",
            self.root / "nonexistent",
        )

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.summary.total, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
