
import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import (
    upload_api,
    project_api,
    chat_api,
    issues_api,
)

from app.security.auth_dependencies import (
    COOKIE_NAME,
    get_auth_service,
)

from app.services.auth_service import AuthService

from app.services.repository_ownership_service import (
    RepositoryOwnershipService,
)


class TestProtectedRepositoryAPI(unittest.TestCase):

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
            "api-owner-a@example.com",
            "Synthetic-password-123!",
        )

        self.user_b = self.auth.register(
            "api-owner-b@example.com",
            "Synthetic-password-456!",
        )

        self.repo_a = self.create_repository(
            self.user_a
        )

        self.repo_b = self.create_repository(
            self.user_b
        )

        self.id_a = self.repo_a["repository_id"]
        self.id_b = self.repo_b["repository_id"]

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

        for module in (
            upload_api,
            project_api,
            chat_api,
            issues_api,
        ):
            self.app.include_router(module.router)

        self.app.dependency_overrides[
            get_auth_service
        ] = lambda: self.auth

        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

        self.origin = {
            "Origin": "http://localhost:5173"
        }

    def create_repository(self, user):

        repository = self.ownership.create_repository(
            owner_id=user["user_id"],
            display_name="SameProject",
            source_type="zip",
        )

        self.assertTrue(
            self.ownership.transition_status(
                user["user_id"],
                repository["repository_id"],
                "indexing",
                "ready",
            )
        )

        return repository

    def authenticate(self, token):

        self.client.cookies.clear()

        self.client.cookies.set(
            COOKIE_NAME,
            token,
        )

    def chat(self, repository_id, headers=None):

        return self.client.post(
            "/chat",
            json={
                "repository_name": repository_id,
                "question": "Explain the project.",
                "top_k": 3,
            },
            headers=(
                self.origin
                if headers is None
                else headers
            ),
        )

    def test_all_endpoints_require_authentication(self):

        requests = [
            ("GET", "/projects", {}),
            (
                "GET",
                f"/projects/{self.id_a}",
                {},
            ),
            (
                "DELETE",
                f"/projects/{self.id_a}",
                {},
            ),
            (
                "GET",
                f"/repository/{self.id_a}/issues",
                {},
            ),
            (
                "POST",
                f"/repository/{self.id_a}/issues/scan",
                {},
            ),
            (
                "POST",
                "/chat",
                {
                    "json": {
                        "repository_name": self.id_a,
                        "question": "Explain the project.",
                        "top_k": 3,
                    }
                },
            ),
            (
                "POST",
                "/repository/github",
                {
                    "json": {
                        "repository_url":
                            "https://github.com/example/project"
                    }
                },
            ),
            (
                "POST",
                "/repository/upload",
                {
                    "files": {
                        "file": (
                            "repository.zip",
                            b"synthetic-test-data",
                            "application/zip",
                        )
                    }
                },
            ),
        ]

        for method, path, arguments in requests:

            with self.subTest(
                method=method,
                path=path,
            ):

                response = self.client.request(
                    method,
                    path,
                    headers=self.origin,
                    **arguments,
                )

                self.assertEqual(
                    response.status_code,
                    401,
                    response.text,
                )

    def test_cross_user_project_details_denied(self):

        self.authenticate(self.token_b)

        with patch.object(
            project_api,
            "ProjectService",
        ) as service:

            response = self.client.get(
                f"/projects/{self.id_a}"
            )

            self.assertEqual(
                response.status_code,
                404,
                response.text,
            )

            service.assert_not_called()

    def test_cross_user_chat_denied(self):

        self.authenticate(self.token_b)

        with patch.object(
            chat_api.agent_graph,
            "invoke",
        ) as invoke:

            response = self.chat(self.id_a)

            self.assertEqual(
                response.status_code,
                404,
                response.text,
            )

            invoke.assert_not_called()

    def test_cross_user_code_issues_denied(self):

        self.authenticate(self.token_b)

        with patch.object(
            issues_api,
            "validate_repository",
        ) as validate:

            response = self.client.get(
                f"/repository/{self.id_a}/issues"
            )

            self.assertEqual(
                response.status_code,
                404,
                response.text,
            )

            validate.assert_not_called()

    def test_cross_user_scan_denied(self):

        self.authenticate(self.token_b)

        with patch.object(
            issues_api,
            "ScanCoordinatorService",
        ) as coordinator:

            response = self.client.post(
                f"/repository/{self.id_a}/issues/scan",
                headers=self.origin,
            )

            self.assertEqual(
                response.status_code,
                404,
                response.text,
            )

            coordinator.assert_not_called()

    def test_cross_user_delete_denied(self):

        self.authenticate(self.token_b)

        with patch.object(
            project_api,
            "ProjectService",
        ) as service:

            response = self.client.delete(
                f"/projects/{self.id_a}",
                headers=self.origin,
            )

            self.assertEqual(
                response.status_code,
                404,
                response.text,
            )

            service.assert_not_called()

        self.assertIsNotNone(
            self.ownership.get_repository(
                self.user_a["user_id"],
                self.id_a,
            )
        )

    def test_project_history_isolated(self):

        for token, expected_id in (
            (self.token_a, self.id_a),
            (self.token_b, self.id_b),
        ):

            with self.subTest(
                repository_id=expected_id
            ):

                self.authenticate(token)

                with patch.object(
                    project_api,
                    "ProjectService",
                ) as service:

                    service.return_value.get_project.side_effect = (
                        lambda repository_id: {
                            "repository_name":
                                repository_id,
                            "total_files": 1,
                        }
                    )

                    response = self.client.get(
                        "/projects"
                    )

                    self.assertEqual(
                        response.status_code,
                        200,
                        response.text,
                    )

                    projects = response.json()[
                        "projects"
                    ]

                    self.assertEqual(
                        len(projects),
                        1,
                    )

                    self.assertEqual(
                        projects[0]["repository_id"],
                        expected_id,
                    )

                    service.return_value.get_project.assert_called_once_with(
                        expected_id
                    )

    def test_owner_project_details_allowed(self):

        self.authenticate(self.token_a)

        with patch.object(
            project_api,
            "ProjectService",
        ) as service:

            service.return_value.get_project.return_value = {
                "repository_name": self.id_a,
                "total_files": 1,
            }

            response = self.client.get(
                f"/projects/{self.id_a}"
            )

            self.assertEqual(
                response.status_code,
                200,
                response.text,
            )

            self.assertEqual(
                response.json()["repository_id"],
                self.id_a,
            )

    def test_owner_chat_uses_authorized_id(self):

        self.authenticate(self.token_a)

        with patch.object(
            chat_api.agent_graph,
            "invoke",
            return_value={
                "answer": "Synthetic test answer.",
                "sources": [],
            },
        ) as invoke:

            response = self.chat(self.id_a)

            self.assertEqual(
                response.status_code,
                200,
                response.text,
            )

            invoke.assert_called_once()

            state = invoke.call_args.args[0]

            self.assertEqual(
                state["repository_name"],
                self.id_a,
            )

    def test_legacy_repository_access_denied(self):

        self.authenticate(self.token_a)

        response = self.client.get(
            "/projects/LegacyProject"
        )

        self.assertEqual(
            response.status_code,
            404,
            response.text,
        )

        response = self.chat("LegacyProject")

        self.assertEqual(
            response.status_code,
            404,
            response.text,
        )

    def test_unknown_and_cross_user_match(self):

        self.authenticate(self.token_b)

        unauthorized = self.client.get(
            f"/projects/{self.id_a}"
        )

        unknown = self.client.get(
            "/projects/repo_" + "0" * 32
        )

        self.assertEqual(
            unauthorized.status_code,
            404,
        )

        self.assertEqual(
            unauthorized.status_code,
            unknown.status_code,
        )

        self.assertEqual(
            unauthorized.json(),
            unknown.json(),
        )

    def test_untrusted_origin_mutations_denied(self):

        self.authenticate(self.token_a)

        for headers in (
            {},
            {"Origin": "null"},
            {"Origin": "https://evil.example"},
        ):

            with self.subTest(headers=headers):

                requests = [
                    (
                        "DELETE",
                        f"/projects/{self.id_a}",
                        {},
                    ),
                    (
                        "POST",
                        f"/repository/{self.id_a}/issues/scan",
                        {},
                    ),
                    (
                        "POST",
                        "/chat",
                        {
                            "json": {
                                "repository_name":
                                    self.id_a,
                                "question": "Explain project.",
                                "top_k": 3,
                            }
                        },
                    ),
                    (
                        "POST",
                        "/repository/github",
                        {
                            "json": {
                                "repository_url":
                                    "https://github.com/example/project"
                            }
                        },
                    ),
                    (
                        "POST",
                        "/repository/upload",
                        {
                            "files": {
                                "file": (
                                    "repository.zip",
                                    b"synthetic-test-data",
                                    "application/zip",
                                )
                            }
                        },
                    ),
                ]

                for method, path, arguments in requests:

                    response = self.client.request(
                        method,
                        path,
                        headers=headers,
                        **arguments,
                    )

                    self.assertEqual(
                        response.status_code,
                        403,
                        response.text,
                    )

    def test_revoked_session_denied(self):

        self.authenticate(self.token_a)

        self.auth.revoke_session(
            self.token_a
        )

        response = self.client.get(
            "/projects"
        )

        self.assertEqual(
            response.status_code,
            401,
            response.text,
        )

    def test_indexing_repository_denied(self):

        self.authenticate(self.token_a)

        repository = self.ownership.create_repository(
            self.user_a["user_id"],
            "IncompleteProject",
            "zip",
        )

        repository_id = repository[
            "repository_id"
        ]

        response = self.client.get(
            f"/projects/{repository_id}"
        )

        self.assertEqual(
            response.status_code,
            404,
            response.text,
        )

        response = self.chat(repository_id)

        self.assertEqual(
            response.status_code,
            404,
            response.text,
        )

    def test_failed_repository_denied(self):

        self.authenticate(self.token_a)

        repository = self.ownership.create_repository(
            self.user_a["user_id"],
            "FailedProject",
            "zip",
        )

        repository_id = repository[
            "repository_id"
        ]

        self.assertTrue(
            self.ownership.transition_status(
                self.user_a["user_id"],
                repository_id,
                "indexing",
                "failed",
            )
        )

        response = self.chat(repository_id)

        self.assertEqual(
            response.status_code,
            404,
            response.text,
        )


if __name__ == "__main__":
    unittest.main()
