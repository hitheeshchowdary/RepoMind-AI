
import sqlite3
import tempfile
import unittest

from contextlib import closing
from pathlib import Path

from app.services.auth_service import AuthService

from app.services.repository_ownership_service import (
    RepositoryOwnershipService,
)


class TestRepositoryOwnership(unittest.TestCase):

    def setUp(self):

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.database_path = (
            Path(temporary.name) / "auth.sqlite3"
        )

        self.auth = AuthService(self.database_path)

        self.service = RepositoryOwnershipService(
            auth_service=self.auth
        )

        self.user_a = self.auth.register(
            "owner-a@example.com",
            "Synthetic-password-123!",
        )["user_id"]

        self.user_b = self.auth.register(
            "owner-b@example.com",
            "Synthetic-password-456!",
        )["user_id"]

    def create(self, owner_id=None, name="ExampleProject"):

        return self.service.create_repository(
            owner_id=owner_id or self.user_a,
            display_name=name,
            source_type="zip",
        )

    def ready(self, owner_id=None, name="ExampleProject"):

        owner_id = owner_id or self.user_a
        repository = self.create(owner_id, name)

        self.assertTrue(
            self.service.transition_status(
                owner_id,
                repository["repository_id"],
                "indexing",
                "ready",
            )
        )

        return self.service.get_repository(
            owner_id,
            repository["repository_id"],
        )

    def test_create_repository(self):

        repository = self.create()

        self.assertEqual(
            repository["owner_id"],
            self.user_a,
        )

        self.assertEqual(
            repository["display_name"],
            "ExampleProject",
        )

        self.assertEqual(
            repository["status"],
            "indexing",
        )

        self.assertTrue(
            self.service.is_valid_repository_id(
                repository["repository_id"]
            )
        )

    def test_unique_repository_ids(self):

        first = self.create()
        second = self.create()

        self.assertNotEqual(
            first["repository_id"],
            second["repository_id"],
        )

    def test_same_name_different_users(self):

        first = self.create(self.user_a)
        second = self.create(self.user_b)

        self.assertEqual(
            first["display_name"],
            second["display_name"],
        )

        self.assertNotEqual(
            first["repository_id"],
            second["repository_id"],
        )

    def test_unknown_owner_rejected(self):

        with self.assertRaises(ValueError):
            self.create("unknown-owner")

    def test_invalid_display_names(self):

        for name in (
            "",
            " ",
            "../project",
            "folder/project",
            "folder\\project",
            "C:project",
            "project\x00",
            "x" * 101,
        ):

            with self.subTest(name=name):

                with self.assertRaises(ValueError):
                    self.create(name=name)

    def test_invalid_source_type(self):

        with self.assertRaises(ValueError):

            self.service.create_repository(
                self.user_a,
                "ExampleProject",
                "unknown",
            )

    def test_github_source_supported(self):

        repository = self.service.create_repository(
            self.user_a,
            "ExampleProject",
            "github",
        )

        self.assertEqual(
            repository["source_type"],
            "github",
        )

    def test_indexing_repository_hidden(self):

        repository = self.create()
        repository_id = repository["repository_id"]

        self.assertIsNone(
            self.service.get_repository(
                self.user_a,
                repository_id,
            )
        )

        self.assertIsNotNone(
            self.service.get_repository(
                self.user_a,
                repository_id,
                ready_only=False,
            )
        )

    def test_ready_repository_visible(self):

        repository = self.ready()

        self.assertEqual(
            repository["status"],
            "ready",
        )

    def test_cross_user_read_denied(self):

        repository = self.ready()

        self.assertIsNone(
            self.service.get_repository(
                self.user_b,
                repository["repository_id"],
                ready_only=False,
            )
        )

    def test_repository_list_isolated(self):

        first = self.ready(self.user_a)
        second = self.ready(self.user_b)

        self.assertEqual(
            self.service.list_repositories(self.user_a),
            [first],
        )

        self.assertEqual(
            self.service.list_repositories(self.user_b),
            [second],
        )

    def test_list_hides_incomplete_repositories(self):

        self.create()

        self.assertEqual(
            self.service.list_repositories(self.user_a),
            [],
        )

        self.assertEqual(
            len(
                self.service.list_repositories(
                    self.user_a,
                    ready_only=False,
                )
            ),
            1,
        )

    def test_cross_user_status_change_denied(self):

        repository = self.create()

        self.assertFalse(
            self.service.transition_status(
                self.user_b,
                repository["repository_id"],
                "indexing",
                "ready",
            )
        )

    def test_invalid_status_transition(self):

        repository = self.create()

        with self.assertRaises(ValueError):

            self.service.transition_status(
                self.user_a,
                repository["repository_id"],
                "indexing",
                "deleting",
            )

    def test_stale_status_transition_rejected(self):

        repository = self.ready()

        self.assertFalse(
            self.service.transition_status(
                self.user_a,
                repository["repository_id"],
                "indexing",
                "failed",
            )
        )

    def test_failed_repository_hidden(self):

        repository = self.create()
        repository_id = repository["repository_id"]

        self.assertTrue(
            self.service.transition_status(
                self.user_a,
                repository_id,
                "indexing",
                "failed",
            )
        )

        self.assertIsNone(
            self.service.get_repository(
                self.user_a,
                repository_id,
            )
        )

    def test_deletion_requires_deleting_status(self):

        repository = self.ready()

        self.assertFalse(
            self.service.delete_record(
                self.user_a,
                repository["repository_id"],
            )
        )

    def test_cross_user_deletion_denied(self):

        repository = self.ready()
        repository_id = repository["repository_id"]

        self.assertTrue(
            self.service.transition_status(
                self.user_a,
                repository_id,
                "ready",
                "deleting",
            )
        )

        self.assertFalse(
            self.service.delete_record(
                self.user_b,
                repository_id,
            )
        )

    def test_owner_deletion(self):

        repository = self.ready()
        repository_id = repository["repository_id"]

        self.assertTrue(
            self.service.transition_status(
                self.user_a,
                repository_id,
                "ready",
                "deleting",
            )
        )

        self.assertIsNone(
            self.service.get_repository(
                self.user_a,
                repository_id,
            )
        )

        self.assertTrue(
            self.service.delete_record(
                self.user_a,
                repository_id,
            )
        )

        self.assertIsNone(
            self.service.get_repository(
                self.user_a,
                repository_id,
                ready_only=False,
            )
        )

    def test_disabled_owner_denied(self):

        repository = self.ready()
        repository_id = repository["repository_id"]

        with closing(
            sqlite3.connect(self.database_path)
        ) as database, database:

            database.execute(
                "UPDATE users SET is_active = 0 "
                "WHERE user_id = ?",
                (self.user_a,),
            )

        self.assertIsNone(
            self.service.get_repository(
                self.user_a,
                repository_id,
                ready_only=False,
            )
        )

        self.assertEqual(
            self.service.list_repositories(
                self.user_a,
                ready_only=False,
            ),
            [],
        )

        with self.assertRaises(ValueError):
            self.create(self.user_a)

    def test_repository_persistence(self):

        repository = self.ready()

        new_service = RepositoryOwnershipService(
            auth_service=AuthService(
                self.database_path
            )
        )

        self.assertEqual(
            new_service.get_repository(
                self.user_a,
                repository["repository_id"],
            ),
            repository,
        )

    def test_invalid_repository_ids(self):

        for repository_id in (
            "",
            None,
            "../ExampleProject",
            "ExampleProject",
            "repo_invalid",
        ):

            with self.subTest(
                repository_id=repository_id
            ):

                self.assertIsNone(
                    self.service.get_repository(
                        self.user_a,
                        repository_id,
                    )
                )


if __name__ == "__main__":
    unittest.main()
