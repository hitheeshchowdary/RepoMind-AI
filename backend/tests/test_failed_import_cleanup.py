
import unittest

from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import BackgroundTasks, HTTPException

from app.api import upload_api
from app.services.rate_limit_service import RateLimitService


class TestFailedImportCleanup(unittest.TestCase):

    def setUp(self):

        self.rid = "repo_" + "a" * 32

        self.user = {
            "user_id": "synthetic-owner"
        }

        self.repo = {
            "repository_id": self.rid,
            "owner_id": self.user["user_id"],
            "display_name": "Demo",
            "status": "indexing",
        }

        self.ownership = Mock()

        self.ownership.create_repository.return_value = (
            self.repo
        )

        self.ownership.get_repository.return_value = (
            self.repo
        )

        self.stack = ExitStack()
        self.addCleanup(self.stack.close)

        # Isolate rate-limiter state for every test.
        self.stack.enter_context(
            patch.object(
                upload_api,
                "rate_limiter",
                RateLimitService(),
            )
        )

        self.upload = self.stack.enter_context(
            patch.object(
                upload_api,
                "UploadService",
            )
        ).return_value

        self.upload.save_and_extract.return_value = (
            Path(self.rid + ".zip"),
            Path(self.rid),
        )

        self.upload.clone_github_repository.return_value = (
            Path(self.rid)
        )

        self.upload._validate_github_url.return_value = (
            "https://github.com/example/Demo.git",
            "Demo",
        )

        self.preflight = self.stack.enter_context(
            patch.object(
                upload_api,
                "ensure_metadata_available",
            )
        )

        self.complete = self.stack.enter_context(
            patch.object(
                upload_api,
                "complete_repository_import",
            )
        )

        self.cleanup = self.stack.enter_context(
            patch.object(
                upload_api,
                "cleanup_failed_import",
            )
        )

    def call_zip(self):

        return upload_api.upload_repository(
            BackgroundTasks(),
            SimpleNamespace(filename="Demo.zip"),
            self.user,
            self.ownership,
            None,
        )

    def call_github(self):

        return upload_api.upload_github_repository(
            upload_api.GitHubRepositoryRequest(
                repository_url=(
                    "https://github.com/example/Demo"
                ),
            ),
            BackgroundTasks(),
            self.user,
            self.ownership,
            None,
        )

    def test_zip_index_failure_cleans(self):

        self.complete.side_effect = RuntimeError(
            "synthetic"
        )

        with self.assertRaises(HTTPException) as error:

            self.call_zip()

        self.assertEqual(
            error.exception.status_code,
            500,
        )

        self.cleanup.assert_called_once_with(
            self.rid
        )

        self.ownership.transition_status.assert_called_with(
            owner_id=self.user["user_id"],
            repository_id=self.rid,
            expected_status="indexing",
            new_status="failed",
        )

    def test_github_index_failure_cleans(self):

        self.complete.side_effect = ValueError(
            "synthetic"
        )

        with self.assertRaises(HTTPException) as error:

            self.call_github()

        self.assertEqual(
            error.exception.status_code,
            400,
        )

        self.cleanup.assert_called_once_with(
            self.rid
        )

    def test_existing_index_collision_preserved(self):

        self.preflight.side_effect = RuntimeError(
            "collision"
        )

        with self.assertRaises(HTTPException):

            self.call_zip()

        self.upload.save_and_extract.assert_not_called()

        self.cleanup.assert_not_called()

    def test_storage_collision_preserved(self):

        self.upload.save_and_extract.side_effect = (
            ValueError("collision")
        )

        with self.assertRaises(HTTPException):

            self.call_zip()

        self.cleanup.assert_not_called()

        self.complete.assert_not_called()

    def test_ready_repository_not_cleaned(self):

        self.ownership.get_repository.return_value = (
            dict(
                self.repo,
                status="ready",
            )
        )

        self.complete.side_effect = RuntimeError(
            "late error"
        )

        with self.assertRaises(HTTPException):

            self.call_zip()

        self.cleanup.assert_not_called()

    def test_success_not_cleaned(self):

        self.complete.return_value = {
            "message": "ok"
        }

        self.assertEqual(
            self.call_zip(),
            {"message": "ok"},
        )

        self.cleanup.assert_not_called()

        self.ownership.transition_status.assert_not_called()


class TestCleanupStorageOperations(unittest.TestCase):

    def setUp(self):

        self.rid = "repo_" + "b" * 32

        self.stack = ExitStack()

        self.addCleanup(self.stack.close)

        self.dense = self.stack.enter_context(
            patch.object(
                upload_api,
                "ChromaService",
            )
        ).return_value

        self.lexical = self.stack.enter_context(
            patch.object(
                upload_api,
                "LexicalSearchService",
            )
        ).return_value

        self.issues = self.stack.enter_context(
            patch.object(
                upload_api,
                "IssueStorageService",
            )
        ).return_value

        self.metadata = self.stack.enter_context(
            patch.object(
                upload_api,
                "RepositoryMetadataService",
            )
        ).return_value

        self.source = self.stack.enter_context(
            patch(
                "app.api.project_api.remove_repository_source"
            )
        )

    def test_cleanup_without_metadata(self):

        self.metadata.get_repository.return_value = None

        self.assertTrue(
            upload_api.cleanup_failed_import(
                self.rid
            )
        )

        self.dense.delete_repository_chunks.assert_called_once_with(
            self.rid
        )

        self.lexical.delete_repository.assert_called_once_with(
            self.rid
        )

        self.issues.delete_scan.assert_called_once_with(
            self.rid
        )

        self.metadata.delete_repository.assert_called_once_with(
            self.rid
        )

        self.source.assert_called_once_with(
            self.rid
        )

    def test_cleanup_continues_after_failure(self):

        self.dense.delete_repository_chunks.side_effect = (
            RuntimeError("synthetic")
        )

        self.assertFalse(
            upload_api.cleanup_failed_import(
                self.rid
            )
        )

        self.lexical.delete_repository.assert_called_once_with(
            self.rid
        )

        self.source.assert_called_once_with(
            self.rid
        )

    def test_invalid_id_rejected(self):

        with self.assertRaises(ValueError):

            upload_api.cleanup_failed_import(
                "../unsafe"
            )

        self.dense.delete_repository_chunks.assert_not_called()

        self.source.assert_not_called()

    def test_preflight_rejects_orphan_dense_index(self):

        self.metadata.get_repository.return_value = None

        self.dense.collection.get.return_value = {
            "ids": ["orphan"]
        }

        with self.assertRaises(RuntimeError):

            upload_api.ensure_metadata_available(
                self.rid
            )

        self.dense.delete_repository_chunks.assert_not_called()


if __name__ == "__main__":
    unittest.main()
