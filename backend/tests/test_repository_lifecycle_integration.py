
import threading
import unittest

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from fastapi import BackgroundTasks, HTTPException

from app.api import chat_api, project_api, issues_api

from app.services.repository_lifecycle_service import (
    RepositoryLifecycleService,
)

from app.services.scan_coordinator_service import (
    ScanCoordinatorService,
)


class TestLifecycleIntegration(unittest.TestCase):

    def setUp(self):

        self.repository_id = "repo_" + "a" * 32

        self.user = {
            "user_id": "synthetic-owner",
        }

        self.repository = {
            "repository_id": self.repository_id,
            "owner_id": self.user["user_id"],
            "display_name": "Synthetic Repository",
            "source_type": "zip",
            "status": "ready",
            "created_at": 1,
            "updated_at": 1,
        }

        self.ownership = Mock()

        self.ownership.get_repository.return_value = (
            self.repository.copy()
        )

    def test_chat_blocks_concurrent_deletion(self):

        chat_entered = threading.Event()
        release_chat = threading.Event()
        delete_started = threading.Event()
        cleanup_entered = threading.Event()

        def generate_answer(state):

            chat_entered.set()

            if not release_chat.wait(timeout=5):
                raise RuntimeError("Test timed out.")

            return {
                "answer": "Synthetic answer.",
                "sources": [],
            }

        def delete_index(repository_id):

            cleanup_entered.set()
            return True

        self.ownership.transition_status.return_value = True
        self.ownership.delete_record.return_value = True

        request = chat_api.ChatRequest(
            repository_name=self.repository_id,
            question="Explain this project.",
        )

        def execute_chat():

            return chat_api.chat(
                request=request,
                user=self.user,
                ownership_service=self.ownership,
                _trusted_origin=None,
            )

        def execute_delete():

            delete_started.set()

            return project_api.delete_project(
                repository_id=self.repository_id,
                user=self.user,
                ownership_service=self.ownership,
                _trusted_origin=None,
            )

        with (
            patch.object(
                chat_api.agent_graph,
                "invoke",
                side_effect=generate_answer,
            ),
            patch.object(
                project_api,
                "ProjectService",
            ) as project_service,
            patch.object(
                project_api,
                "remove_repository_source",
            ),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):

            project_service.return_value.delete_project.side_effect = (
                delete_index
            )

            chat_future = pool.submit(execute_chat)

            try:

                self.assertTrue(
                    chat_entered.wait(timeout=2)
                )

                delete_future = pool.submit(
                    execute_delete
                )

                self.assertTrue(
                    delete_started.wait(timeout=2)
                )

                self.assertFalse(
                    cleanup_entered.wait(timeout=0.15),
                    "Deletion overlapped with active chat.",
                )

                self.ownership.transition_status.assert_not_called()

            finally:
                release_chat.set()

            self.assertEqual(
                chat_future.result(timeout=5)["answer"],
                "Synthetic answer.",
            )

            result = delete_future.result(timeout=5)

            self.assertTrue(
                cleanup_entered.is_set()
            )

            self.assertEqual(
                result["repository_id"],
                self.repository_id,
            )

    def test_stale_project_authorization_rejected(self):

        self.ownership.get_repository.return_value = None

        with patch.object(
            project_api,
            "ProjectService",
        ) as service:

            with self.assertRaises(HTTPException) as error:

                project_api.get_project(
                    repository=self.repository,
                    ownership_service=self.ownership,
                )

            self.assertEqual(
                error.exception.status_code,
                404,
            )

            service.assert_not_called()

    def test_stale_issue_authorization_rejected(self):

        self.ownership.get_repository.return_value = None

        with patch.object(
            issues_api,
            "validate_repository",
        ) as validate:

            with self.assertRaises(HTTPException) as error:

                issues_api.get_repository_issues(
                    repository=self.repository,
                    ownership_service=self.ownership,
                )

            self.assertEqual(
                error.exception.status_code,
                404,
            )

            validate.assert_not_called()

    def test_stale_scan_authorization_rejected(self):

        self.ownership.get_repository.return_value = None

        tasks = BackgroundTasks()

        with patch.object(
            issues_api,
            "ScanCoordinatorService",
        ) as coordinator:

            with self.assertRaises(HTTPException) as error:

                issues_api.scan_repository_issues(
                    background_tasks=tasks,
                    repository=self.repository,
                    ownership_service=self.ownership,
                )

            self.assertEqual(
                error.exception.status_code,
                404,
            )

            coordinator.assert_not_called()

            self.assertEqual(
                len(tasks.tasks),
                0,
            )

    def test_background_scan_after_deletion_is_skipped(self):

        coordinator = ScanCoordinatorService.__new__(
            ScanCoordinatorService
        )

        coordinator.storage = Mock()

        coordinator.storage.get_scan.return_value = None

        with patch(
            "app.services.scan_coordinator_service.CodeAnalysisService"
        ) as scanner:

            coordinator.run_scan(
                repository_name=self.repository_id,
                repository_path="synthetic/deleted",
                scan_id="deleted-scan-id",
            )

            scanner.assert_not_called()

            coordinator.storage.update_scan_if_current.assert_not_called()

    def test_chat_revalidates_after_waiting_for_lock(self):

        request = chat_api.ChatRequest(
            repository_name=self.repository_id,
            question="Explain the repository.",
        )

        request_started = threading.Event()

        def execute_chat():

            request_started.set()

            return chat_api.chat(
                request=request,
                user=self.user,
                ownership_service=self.ownership,
                _trusted_origin=None,
            )

        with (
            patch.object(
                chat_api.agent_graph,
                "invoke",
            ) as graph,
            ThreadPoolExecutor(max_workers=1) as pool,
        ):

            with RepositoryLifecycleService.operation(
                self.repository_id
            ):

                future = pool.submit(execute_chat)

                self.assertTrue(
                    request_started.wait(timeout=2)
                )

                # Simulate deletion completing while
                # the chat request waits for the lock.

                self.ownership.get_repository.return_value = None

            with self.assertRaises(HTTPException) as error:

                future.result(timeout=5)

            self.assertEqual(
                error.exception.status_code,
                404,
            )

            graph.assert_not_called()


if __name__ == "__main__":
    unittest.main()
