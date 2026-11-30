
import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI, Depends, HTTPException
from fastapi.testclient import TestClient

from app.services.auth_service import AuthService

from app.services.repository_ownership_service import (
    RepositoryOwnershipService,
)

from app.security.auth_dependencies import (
    COOKIE_NAME,
    get_auth_service,
)

from app.security.repository_dependencies import (
    authorize_repository,
    require_owned_repository,
    require_owned_repository_mutation,
)


class TestRepositoryAuthorization(unittest.TestCase):

    def setUp(self):

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.auth = AuthService(
            Path(temporary.name) / "auth.sqlite3"
        )

        self.ownership = RepositoryOwnershipService(
            auth_service=self.auth
        )

        self.user_a = self.auth.register(
            "owner-a@example.com",
            "Synthetic-password-123!",
        )

        self.user_b = self.auth.register(
            "owner-b@example.com",
            "Synthetic-password-456!",
        )

        self.repository = (
            self.ownership.create_repository(
                owner_id=self.user_a["user_id"],
                display_name="ExampleProject",
                source_type="zip",
            )
        )

        self.repository_id = (
            self.repository["repository_id"]
        )

        self.assertTrue(
            self.ownership.transition_status(
                self.user_a["user_id"],
                self.repository_id,
                "indexing",
                "ready",
            )
        )

        self.token_a = self.auth.create_session(
            self.user_a["user_id"]
        )["token"]

        self.token_b = self.auth.create_session(
            self.user_b["user_id"]
        )["token"]

        environment = patch.dict(
            os.environ,
            {
                "AUTH_LOCAL_DEV": "true",
                "FRONTEND_ORIGIN": "",
            },
        )

        environment.start()
        self.addCleanup(environment.stop)

        self.app = FastAPI()

        self.app.dependency_overrides[
            get_auth_service
        ] = lambda: self.auth

        @self.app.get("/repositories/{repository_id}")
        def read_repository(
            repository: dict = Depends(
                require_owned_repository
            ),
        ):
            return repository

        @self.app.post("/repositories/{repository_id}")
        def mutate_repository(
            repository: dict = Depends(
                require_owned_repository_mutation
            ),
        ):
            return {
                "repository_id": repository[
                    "repository_id"
                ]
            }

        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

        self.origin = {
            "Origin": "http://localhost:5173"
        }

    def authenticate(self, token):

        self.client.cookies.clear()

        self.client.cookies.set(
            COOKIE_NAME,
            token,
        )

    def read(self, repository_id=None):

        repository_id = (
            repository_id
            if repository_id is not None
            else self.repository_id
        )

        return self.client.get(
            f"/repositories/{repository_id}"
        )

    def mutate(self, headers=None):

        return self.client.post(
            f"/repositories/{self.repository_id}",
            headers=headers or {},
        )

    def test_unauthenticated_access_denied(self):

        self.assertEqual(
            self.read().status_code,
            401,
        )

    def test_invalid_session_denied(self):

        self.authenticate("invalid-session-token")

        self.assertEqual(
            self.read().status_code,
            401,
        )

    def test_owner_access_allowed(self):

        self.authenticate(self.token_a)

        response = self.read()

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertEqual(
            response.json()["repository_id"],
            self.repository_id,
        )

    def test_cross_user_access_denied(self):

        self.authenticate(self.token_b)

        response = self.read()

        self.assertEqual(
            response.status_code,
            404,
        )

        self.assertEqual(
            response.json(),
            {"detail": "Repository not found."},
        )

    def test_nonexistent_repository_denied(self):

        self.authenticate(self.token_a)

        response = self.read(
            "repo_" + "0" * 32
        )

        self.assertEqual(
            response.status_code,
            404,
        )

    def test_invalid_repository_id_denied(self):

        self.authenticate(self.token_a)

        self.assertEqual(
            self.read(
                "ExampleProject"
            ).status_code,
            404,
        )

    def test_indexing_repository_denied(self):

        repository = self.ownership.create_repository(
            self.user_a["user_id"],
            "IndexingProject",
            "zip",
        )

        self.authenticate(self.token_a)

        self.assertEqual(
            self.read(
                repository["repository_id"]
            ).status_code,
            404,
        )

    def test_failed_repository_denied(self):

        repository = self.ownership.create_repository(
            self.user_a["user_id"],
            "FailedProject",
            "zip",
        )

        repository_id = repository["repository_id"]

        self.assertTrue(
            self.ownership.transition_status(
                self.user_a["user_id"],
                repository_id,
                "indexing",
                "failed",
            )
        )

        self.authenticate(self.token_a)

        self.assertEqual(
            self.read(repository_id).status_code,
            404,
        )

    def test_deleting_repository_denied(self):

        self.assertTrue(
            self.ownership.transition_status(
                self.user_a["user_id"],
                self.repository_id,
                "ready",
                "deleting",
            )
        )

        self.authenticate(self.token_a)

        self.assertEqual(
            self.read().status_code,
            404,
        )

    def test_owner_mutation_allowed(self):

        self.authenticate(self.token_a)

        self.assertEqual(
            self.mutate(
                self.origin
            ).status_code,
            200,
        )

    def test_cross_user_mutation_denied(self):

        self.authenticate(self.token_b)

        self.assertEqual(
            self.mutate(
                self.origin
            ).status_code,
            404,
        )

    def test_untrusted_origin_denied(self):

        self.authenticate(self.token_a)

        response = self.mutate({
            "Origin": "https://evil.example"
        })

        self.assertEqual(
            response.status_code,
            403,
        )

    def test_missing_origin_denied(self):

        self.authenticate(self.token_a)

        self.assertEqual(
            self.mutate().status_code,
            403,
        )

    def test_revoked_session_denied(self):

        self.authenticate(self.token_a)

        self.assertTrue(
            self.auth.revoke_session(
                self.token_a
            )
        )

        self.assertEqual(
            self.read().status_code,
            401,
        )

    def test_missing_and_unauthorized_match(self):

        self.authenticate(self.token_b)

        unauthorized = self.read()

        missing = self.read(
            "repo_" + "0" * 32
        )

        self.assertEqual(
            unauthorized.status_code,
            404,
        )

        self.assertEqual(
            unauthorized.status_code,
            missing.status_code,
        )

        self.assertEqual(
            unauthorized.json(),
            missing.json(),
        )

    def test_direct_authorization_allowed(self):

        repository = authorize_repository(
            repository_id=self.repository_id,
            user=self.user_a,
            ownership_service=self.ownership,
        )

        self.assertEqual(
            repository["repository_id"],
            self.repository_id,
        )

    def test_direct_cross_user_authorization_denied(self):

        with self.assertRaises(
            HTTPException
        ) as context:

            authorize_repository(
                repository_id=self.repository_id,
                user=self.user_b,
                ownership_service=self.ownership,
            )

        self.assertEqual(
            context.exception.status_code,
            404,
        )


if __name__ == "__main__":
    unittest.main()
