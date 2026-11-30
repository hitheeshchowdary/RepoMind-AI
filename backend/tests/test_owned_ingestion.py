
import io
import subprocess
import tempfile
import unittest
import uuid
import zipfile

from pathlib import Path
from unittest.mock import patch

from fastapi import UploadFile

from app.services.upload_service import UploadService


class TestOwnedIngestion(unittest.TestCase):

    def setUp(self):

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)

        self.service = UploadService.__new__(
            UploadService
        )

        self.service.upload_dir = (
            self.root / "uploads"
        )

        self.service.extracted_dir = (
            self.service.upload_dir / "extracted"
        )

        self.service.extracted_dir.mkdir(
            parents=True
        )

        self.id_a = f"repo_{uuid.uuid4().hex}"
        self.id_b = f"repo_{uuid.uuid4().hex}"

        self.url = (
            "https://github.com/example/repository"
        )

    def make_zip(
        self,
        entries,
        filename="repository.zip",
    ):

        buffer = io.BytesIO()

        with zipfile.ZipFile(
            buffer,
            "w",
            zipfile.ZIP_DEFLATED,
        ) as archive:

            for name, content in entries:
                archive.writestr(name, content)

        buffer.seek(0)

        upload = UploadFile(
            file=buffer,
            filename=filename,
        )

        self.addCleanup(buffer.close)

        return upload

    def upload(
        self,
        repository_id,
        content="value = 1",
    ):

        return self.service.save_and_extract(
            self.make_zip([
                ("main.py", content)
            ]),
            repository_id=repository_id,
        )

    def fake_clone(self, command, **kwargs):

        checkout = Path(command[-1])

        checkout.mkdir()

        (checkout / "main.py").write_text(
            "value = 2",
            encoding="utf-8",
        )

        (checkout / ".env").write_text(
            "EXAMPLE=test",
            encoding="utf-8",
        )

        return subprocess.CompletedProcess(
            command,
            0,
        )

    def clone(self, repository_id):

        with patch(
            "app.services.upload_service.subprocess.run",
            side_effect=self.fake_clone,
        ):

            return self.service.clone_github_repository(
                self.url,
                repository_id=repository_id,
            )

    def test_same_zip_name_isolated(self):

        zip_a, root_a = self.upload(
            self.id_a,
            "value = 1",
        )

        zip_b, root_b = self.upload(
            self.id_b,
            "value = 2",
        )

        self.assertNotEqual(zip_a, zip_b)
        self.assertNotEqual(root_a, root_b)

        self.assertEqual(root_a.name, self.id_a)
        self.assertEqual(root_b.name, self.id_b)

        self.assertEqual(
            zip_a.name,
            f"{self.id_a}.zip",
        )

        self.assertEqual(
            zip_b.name,
            f"{self.id_b}.zip",
        )

        self.assertEqual(
            (root_a / "main.py").read_text(),
            "value = 1",
        )

        self.assertEqual(
            (root_b / "main.py").read_text(),
            "value = 2",
        )

    def test_same_github_name_isolated(self):

        root_a = self.clone(self.id_a)
        root_b = self.clone(self.id_b)

        self.assertNotEqual(root_a, root_b)

        self.assertEqual(root_a.name, self.id_a)
        self.assertEqual(root_b.name, self.id_b)

        self.assertTrue(
            (root_a / "main.py").is_file()
        )

        self.assertTrue(
            (root_b / "main.py").is_file()
        )

        self.assertFalse(
            (root_a / ".env").exists()
        )

        self.assertFalse(
            (root_b / ".env").exists()
        )

    def test_existing_zip_repository_preserved(self):

        old_zip, old_root = (
            self.service.save_and_extract(
                self.make_zip([
                    ("main.py", "legacy = 1")
                ])
            )
        )

        original_archive = old_zip.read_bytes()

        self.upload(
            self.id_a,
            "new_value = 2",
        )

        self.assertEqual(
            (old_root / "main.py").read_text(),
            "legacy = 1",
        )

        self.assertEqual(
            old_zip.read_bytes(),
            original_archive,
        )

    def test_existing_github_repository_preserved(self):

        legacy = (
            self.service.extracted_dir
            / "repository"
        )

        legacy.mkdir()

        (legacy / "old.py").write_text(
            "legacy = 1",
            encoding="utf-8",
        )

        imported = self.clone(self.id_a)

        self.assertNotEqual(imported, legacy)

        self.assertEqual(
            (legacy / "old.py").read_text(),
            "legacy = 1",
        )

    def test_invalid_repository_ids_rejected(self):

        for repository_id in (
            "",
            "../repository",
            "../../outside",
            "repository",
            "repo_invalid",
            "repo_" + "A" * 32,
            "repo_" + "a" * 33,
            "repo_" + "a" * 31,
            123,
        ):

            with self.subTest(
                repository_id=repository_id
            ):

                with self.assertRaises(ValueError):

                    self.upload(repository_id)

                with patch(
                    "app.services.upload_service.subprocess.run"
                ) as run:

                    with self.assertRaises(ValueError):

                        self.service.clone_github_repository(
                            self.url,
                            repository_id=repository_id,
                        )

                    run.assert_not_called()

    def test_zip_wrapper_normalization(self):

        _, root = self.service.save_and_extract(
            self.make_zip([
                (
                    "repository/main.py",
                    "value = 1",
                )
            ]),
            repository_id=self.id_a,
        )

        self.assertTrue(
            (root / "main.py").is_file()
        )

        self.assertFalse(
            (root / "repository").exists()
        )

    def test_zip_failure_does_not_publish(self):

        with self.assertRaises(ValueError):

            self.service.save_and_extract(
                self.make_zip([
                    (
                        "../outside.py",
                        "value = 1",
                    )
                ]),
                repository_id=self.id_a,
            )

        self.assertFalse(
            (
                self.service.extracted_dir
                / self.id_a
            ).exists()
        )

        self.assertFalse(
            (
                self.service.upload_dir
                / f"{self.id_a}.zip"
            ).exists()
        )

    def test_github_failure_does_not_publish(self):

        with patch(
            "app.services.upload_service.subprocess.run",
            side_effect=subprocess.CalledProcessError(
                128,
                "git",
            ),
        ):

            with self.assertRaises(RuntimeError):

                self.service.clone_github_repository(
                    self.url,
                    repository_id=self.id_a,
                )

        self.assertFalse(
            (
                self.service.extracted_dir
                / self.id_a
            ).exists()
        )

    def test_existing_storage_cannot_be_overwritten(self):

        destination, root = self.upload(
            self.id_a,
            "value = 1",
        )

        original_archive = destination.read_bytes()

        with self.assertRaises(ValueError):

            self.upload(
                self.id_a,
                "value = 2",
            )

        with patch(
            "app.services.upload_service.subprocess.run"
        ) as run:

            with self.assertRaises(ValueError):
                self.service.clone_github_repository(
                    self.url,
                    repository_id=self.id_a,
                )

            run.assert_not_called()

        self.assertEqual(
            (root / "main.py").read_text(),
            "value = 1",
        )

        self.assertEqual(
            destination.read_bytes(),
            original_archive,
        )

    def test_case_insensitive_collision_rejected(self):

        existing = (
            self.service.extracted_dir
            / self.id_a.upper()
        )

        existing.mkdir()

        with self.assertRaises(ValueError):
            self.upload(self.id_a)

        self.assertTrue(existing.is_dir())

    def test_orphan_archive_cannot_be_overwritten(self):

        existing = (
            self.service.upload_dir
            / f"{self.id_a}.zip"
        )

        existing.write_bytes(b"original")

        with self.assertRaises(ValueError):
            self.upload(self.id_a)

        self.assertEqual(
            existing.read_bytes(),
            b"original",
        )

    def test_zip_publication_failure_cleanup(self):

        with patch(
            "app.services.upload_service.os.replace",
            side_effect=OSError(
                "Simulated publication failure"
            ),
        ):

            with self.assertRaises(OSError):
                self.upload(self.id_a)

        self.assertFalse(
            (
                self.service.extracted_dir
                / self.id_a
            ).exists()
        )

        self.assertFalse(
            (
                self.service.upload_dir
                / f"{self.id_a}.zip"
            ).exists()
        )

    def test_github_to_zip_collision_rejected(self):

        root = self.clone(self.id_a)

        with self.assertRaises(ValueError):
            self.upload(self.id_a)

        self.assertEqual(
            (root / "main.py").read_text(),
            "value = 2",
        )


if __name__ == "__main__":
    unittest.main()
