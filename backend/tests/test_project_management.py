
import unittest
from unittest.mock import patch, Mock

from app.services.project_service import ProjectService


class TestProjectManagement(unittest.TestCase):

    def setUp(self):
        self.service = ProjectService()

        self.metadata = Mock()
        self.chroma = Mock()
        self.lexical = Mock()
        self.issues = Mock()

        self.repository_name = "test-repository"

        self.repository = {
            "repository_name": self.repository_name,
            "files": [
                {
                    "path": "sample.py",
                    "language": "Python",
                }
            ],
        }

        self.metadata.get_repository.return_value = (
            self.repository
        )

        patchers = [
            patch(
                "app.services.project_service."
                "RepositoryMetadataService",
                return_value=self.metadata,
            ),
            patch(
                "app.vectorstore.chroma_service.ChromaService",
                return_value=self.chroma,
            ),
            patch(
                "app.services.project_service."
                "LexicalSearchService",
                return_value=self.lexical,
            ),
            patch(
                "app.services.project_service."
                "IssueStorageService",
                return_value=self.issues,
            ),
        ]

        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_get_projects(self):
        self.metadata.get_all_repositories.return_value = [
            self.repository
        ]

        result = self.service.get_projects()

        self.assertEqual(result, [self.repository])

    def test_empty_project_history(self):
        self.metadata.get_all_repositories.return_value = []

        self.assertEqual(
            self.service.get_projects(),
            [],
        )

    def test_get_existing_project(self):
        result = self.service.get_project(
            self.repository_name
        )

        self.assertEqual(result, self.repository)

        self.metadata.get_repository.assert_called_once_with(
            self.repository_name
        )

    def test_get_missing_project(self):
        self.metadata.get_repository.return_value = None

        result = self.service.get_project("missing")

        self.assertIsNone(result)

    def test_delete_existing_project(self):
        result = self.service.delete_project(
            self.repository_name
        )

        self.assertTrue(result)

        self.chroma.delete_repository_chunks.assert_called_once_with(
            self.repository_name
        )

        self.lexical.delete_repository.assert_called_once_with(
            self.repository_name
        )

        self.issues.delete_scan.assert_called_once_with(
            self.repository_name
        )

        self.metadata.delete_repository.assert_called_once_with(
            self.repository_name
        )

    def test_delete_missing_project(self):
        self.metadata.get_repository.return_value = None

        result = self.service.delete_project("missing")

        self.assertFalse(result)

        self.chroma.delete_repository_chunks.assert_not_called()
        self.lexical.delete_repository.assert_not_called()
        self.issues.delete_scan.assert_not_called()
        self.metadata.delete_repository.assert_not_called()

    def test_invalid_repository_names(self):
        invalid_names = [
            "",
            " ",
            ".",
            "..",
            "../another-repository",
            "folder/repository",
            "folder\\repository",
            "C:repository",
            "a" * 201,
            "invalid\x00name",
        ]

        for name in invalid_names:
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    self.service.delete_project(name)

        self.metadata.get_repository.assert_not_called()
        self.chroma.delete_repository_chunks.assert_not_called()
        self.lexical.delete_repository.assert_not_called()
        self.issues.delete_scan.assert_not_called()

    def test_chroma_failure_preserves_metadata(self):
        self.chroma.delete_repository_chunks.side_effect = (
            RuntimeError("Simulated Chroma failure")
        )

        with self.assertRaises(RuntimeError):
            self.service.delete_project(
                self.repository_name
            )

        self.metadata.delete_repository.assert_not_called()
        self.lexical.delete_repository.assert_not_called()
        self.issues.delete_scan.assert_not_called()

    def test_lexical_failure_preserves_metadata(self):
        self.lexical.delete_repository.side_effect = (
            RuntimeError("Simulated lexical failure")
        )

        with self.assertRaises(RuntimeError):
            self.service.delete_project(
                self.repository_name
            )

        self.metadata.delete_repository.assert_not_called()
        self.issues.delete_scan.assert_not_called()

    def test_issue_cleanup_failure_preserves_metadata(self):
        self.issues.delete_scan.side_effect = (
            RuntimeError("Simulated issue cleanup failure")
        )

        with self.assertRaises(RuntimeError):
            self.service.delete_project(
                self.repository_name
            )

        self.metadata.delete_repository.assert_not_called()

    def test_metadata_deleted_last(self):
        tracker = Mock()

        tracker.attach_mock(
            self.chroma.delete_repository_chunks,
            "delete_dense",
        )

        tracker.attach_mock(
            self.lexical.delete_repository,
            "delete_lexical",
        )

        tracker.attach_mock(
            self.issues.delete_scan,
            "delete_issues",
        )

        tracker.attach_mock(
            self.metadata.delete_repository,
            "delete_metadata",
        )

        self.service.delete_project(
            self.repository_name
        )

        operations = [
            call[0]
            for call in tracker.mock_calls
        ]

        self.assertEqual(
            operations,
            [
                "delete_dense",
                "delete_lexical",
                "delete_issues",
                "delete_metadata",
            ],
        )

    def test_entire_collection_never_deleted(self):
        self.service.delete_project(
            self.repository_name
        )

        self.chroma.delete_collection.assert_not_called()
        self.chroma.reset_collection.assert_not_called()


if __name__ == "__main__":
    unittest.main()
