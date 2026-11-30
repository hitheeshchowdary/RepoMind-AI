
import tempfile
import unittest

from pathlib import Path

from app.services.file_security_service import (
    FileSecurityService,
)


class TestFileSecurity(unittest.TestCase):

    def test_salesforce_directory(self):
        self.assertTrue(
            FileSecurityService.should_ignore_directory(".sf")
        )

    def test_sensitive_directories(self):
        for name in [
            ".ssh", ".aws", ".azure",
            ".kube", ".gnupg", "secrets",
        ]:
            with self.subTest(name=name):
                self.assertTrue(
                    FileSecurityService.should_ignore_directory(name)
                )

    def test_generated_directories(self):
        for name in [
            "node_modules", ".venv",
            "__pycache__", ".ruff_cache",
            "dist", "build",
        ]:
            with self.subTest(name=name):
                self.assertTrue(
                    FileSecurityService.should_ignore_directory(name)
                )

    def test_environment_files(self):
        for name in [
            ".env", ".env.local",
            ".env.production", ".ENV",
            "production.env", ".env.example",
        ]:
            with self.subTest(name=name):
                self.assertTrue(
                    FileSecurityService.should_ignore_file(name)
                )

    def test_private_keys(self):
        for name in [
            "private.pem", "server.key",
            "certificate.pfx", "id_rsa",
            "id_ed25519",
        ]:
            with self.subTest(name=name):
                self.assertTrue(
                    FileSecurityService.should_ignore_file(name)
                )

    def test_credentials(self):
        for name in [
            "credentials.json", "secrets.yaml",
            "token.json", "client_secret_123.json",
            "service-account-example.json",
        ]:
            with self.subTest(name=name):
                self.assertTrue(
                    FileSecurityService.should_ignore_file(name)
                )

    def test_normal_source_files(self):
        for name in [
            "main.py", "App.jsx",
            "README.md", "requirements.txt",
            "package.json", "test_parser.py",
        ]:
            with self.subTest(name=name):
                self.assertFalse(
                    FileSecurityService.should_ignore_file(name)
                )

    def test_nested_sensitive_path(self):
        self.assertTrue(
            FileSecurityService.should_ignore_path(
                "project/.sf/orgs/catalog.json"
            )
        )

    def test_nested_tooling_path(self):
        self.assertTrue(
            FileSecurityService.should_ignore_path(
                ".github/modernize/report.json"
            )
        )

    def test_windows_path(self):
        self.assertTrue(
            FileSecurityService.should_ignore_path(
                r"project\.sf\catalog.json"
            )
        )

    def test_normal_relative_path(self):
        self.assertFalse(
            FileSecurityService.should_ignore_path(
                "backend/app/main.py"
            )
        )

    def test_invalid_relative_paths(self):
        for path in [
            "../outside.py",
            "folder/../../outside.py",
            "/outside.py",
            "C:/outside.py",
            "",
            "folder//main.py",
        ]:
            with self.subTest(path=path):
                self.assertTrue(
                    FileSecurityService.should_ignore_path(path)
                )

    def test_case_insensitive_policy(self):
        self.assertTrue(
            FileSecurityService.should_ignore_path(
                "PROJECT/.SF/catalog.JSON"
            )
        )

    def test_path_inside_repository(self):
        with tempfile.TemporaryDirectory() as temp:

            root = Path(temp)
            source = root / "main.py"
            source.write_text(
                "print('test')",
                encoding="utf-8",
            )

            self.assertTrue(
                FileSecurityService.is_safe_path(
                    root, source
                )
            )

    def test_path_outside_repository(self):
        with tempfile.TemporaryDirectory() as temp:

            base = Path(temp)
            root = base / "repository"
            root.mkdir()

            outside = base / "outside.py"
            outside.write_text(
                "test",
                encoding="utf-8",
            )

            self.assertFalse(
                FileSecurityService.is_safe_path(
                    root, outside
                )
            )

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as temp:

            root = Path(temp)

            self.assertFalse(
                FileSecurityService.is_safe_path(
                    root, root / "missing.py"
                )
            )

    def test_symbolic_link(self):
        with tempfile.TemporaryDirectory() as temp:

            base = Path(temp)
            root = base / "repository"
            root.mkdir()

            outside = base / "outside.py"
            outside.write_text(
                "test",
                encoding="utf-8",
            )

            link = root / "linked.py"

            try:
                link.symlink_to(outside)
            except OSError:
                self.skipTest(
                    "Symbolic link permissions unavailable."
                )

            self.assertFalse(
                FileSecurityService.is_safe_path(
                    root, link
                )
            )


if __name__ == "__main__":
    unittest.main()
