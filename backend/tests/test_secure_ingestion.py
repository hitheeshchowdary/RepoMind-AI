
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from app.parser.repository_parser import (
    parse_repository,
)

from app.parser.python_parser import (
    parse_python_source,
)

from app.services.file_reader_service import (
    FileReaderService,
)

from app.services.code_analysis_service import (
    CodeAnalysisService,
)


class TestSecureIngestion(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()

        self.addCleanup(self.temp.cleanup)

        self.base = Path(self.temp.name)

        self.root = self.base / "repository"

        self.root.mkdir()

    def create_file(self, relative_path, content):

        path = self.root / relative_path

        path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        path.write_text(
            content,
            encoding="utf-8",
        )

        return path

    def get_parsed_paths(self):

        files = parse_repository(str(self.root))

        return {
            file["relative_path"]
            for file in files
        }

    def test_normal_source_preserved(self):

        self.create_file(
            "src/main.py",
            "def hello():\n    return 1\n",
        )

        self.create_file(
            "README.md",
            "# Test repository",
        )

        self.assertEqual(
            self.get_parsed_paths(),
            {"src/main.py", "README.md"},
        )

    def test_sensitive_directories_excluded(self):

        self.create_file("main.py", "value = 1")

        self.create_file(
            ".sf/orgs/catalog.json",
            '{"example": "excluded"}',
        )

        self.create_file(
            ".aws/settings.json",
            '{"example": "excluded"}',
        )

        self.create_file(
            "secrets/config.py",
            'secret = "synthetic-test-value"',
        )

        self.assertEqual(
            self.get_parsed_paths(),
            {"main.py"},
        )

    def test_sensitive_filenames_excluded(self):

        self.create_file("main.py", "value = 1")

        self.create_file(
            "credentials.json",
            '{"secret": "synthetic-test-value"}',
        )

        self.create_file(
            "config/token.json",
            '{"token": "synthetic-test-value"}',
        )

        self.create_file(
            ".env.local",
            "EXAMPLE=test",
        )

        self.assertEqual(
            self.get_parsed_paths(),
            {"main.py"},
        )

    def test_nested_tooling_excluded(self):

        self.create_file(
            ".github/modernize/report.json",
            "{}",
        )

        self.create_file(
            ".github/workflows/build.yml",
            "name: build",
        )

        self.assertEqual(
            self.get_parsed_paths(),
            {".github/workflows/build.yml"},
        )

    def test_oversized_file_excluded(self):

        self.create_file(
            "large.py",
            "x" * (
                FileReaderService.MAX_FILE_SIZE_BYTES + 1
            ),
        )

        self.assertEqual(
            self.get_parsed_paths(),
            set(),
        )

    def test_python_ast_extraction(self):

        result = parse_python_source(
            "import os\n"
            "class Example:\n"
            "    pass\n"
            "def hello():\n"
            "    return 1\n"
            "async def process():\n"
            "    return 2\n"
        )

        self.assertEqual(
            set(result["functions"]),
            {"hello", "process"},
        )

        self.assertEqual(
            result["classes"],
            ["Example"],
        )

        self.assertIn("os", result["imports"])

    def test_python_source_read_once(self):

        self.create_file(
            "main.py",
            "def hello():\n    return 1\n",
        )

        original = FileReaderService.read_file

        with patch.object(
            FileReaderService,
            "read_file",
            autospec=True,
            side_effect=original,
        ) as reader:

            files = parse_repository(str(self.root))

        self.assertEqual(reader.call_count, 1)

        self.assertEqual(
            files[0]["functions"],
            ["hello"],
        )

    def test_invalid_python_source_preserved(self):

        self.create_file(
            "invalid.py",
            "def broken(\n",
        )

        files = parse_repository(str(self.root))

        self.assertEqual(len(files), 1)

        self.assertEqual(
            files[0]["functions"],
            [],
        )

        self.assertTrue(files[0]["chunks"])

    def test_symbolic_link_excluded(self):

        outside = self.base / "outside.py"

        outside.write_text(
            "external_value = 1",
            encoding="utf-8",
        )

        link = self.root / "linked.py"

        try:

            link.symlink_to(outside)

        except OSError:

            self.skipTest(
                "Symbolic link permissions unavailable."
            )

        self.assertEqual(
            self.get_parsed_paths(),
            set(),
        )

    def test_symbolic_link_root_rejected(self):

        alias = self.base / "linked_repository"

        try:

            alias.symlink_to(
                self.root,
                target_is_directory=True,
            )

        except OSError:

            self.skipTest(
                "Symbolic link permissions unavailable."
            )

        with self.assertRaises(ValueError):

            parse_repository(str(alias))

    def test_scanner_sensitive_input_excluded(self):

        self.create_file(
            "main.py",
            "value = 1",
        )

        self.create_file(
            ".sf/private.py",
            "return_invalid_name",
        )

        self.create_file(
            "secrets/config.py",
            'password = "synthetic-test-value"',
        )

        self.create_file(
            ".github/modernize/tool.py",
            "undefined_value",
        )

        scan_root = self.base / "scan_input"

        scan_root.mkdir()

        service = CodeAnalysisService()

        file_map, skipped = service._prepare_files(
            self.root.resolve(),
            scan_root,
        )

        self.assertEqual(
            set(file_map.values()),
            {"main.py"},
        )

        self.assertEqual(
            len(list(scan_root.glob("*.py"))),
            1,
        )

    def test_scanner_linked_root_rejected(self):

        alias = self.base / "linked_repository"

        try:

            alias.symlink_to(
                self.root,
                target_is_directory=True,
            )

        except OSError:

            self.skipTest(
                "Symbolic link permissions unavailable."
            )

        result = CodeAnalysisService().scan_repository(
            "test-repository",
            alias,
        )

        self.assertEqual(
            result.status,
            "failed",
        )


if __name__ == "__main__":
    unittest.main()
