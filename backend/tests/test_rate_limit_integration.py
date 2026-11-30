"""API integration checks with fresh limiter and mocked downstream services."""
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.testclient import TestClient

from app.api import auth_api, chat_api, project_api, issues_api, upload_api
from app.security.auth_dependencies import get_auth_service, require_user, require_trusted_origin
from app.security.repository_dependencies import get_ownership_service, require_owned_repository, require_owned_repository_mutation
from app.services.rate_limit_service import RateLimitService


class TestRateLimitIntegration(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.limiter = RateLimitService()
        self.user = {"user_id": "owner-a"}
        self.repo = {"repository_id": "repo_" + "a" * 32, "owner_id": "owner-a"}
        self.auth = Mock()
        self.auth.authenticate.return_value = None
        self.auth.register.return_value = {"user_id": "synthetic", "email": "test@example.com", "created_at": 1}
        self.ownership = Mock()
        self.ownership.get_repository.return_value = None
        self.ownership.list_repositories.return_value = []
        app = FastAPI()
        for module in (auth_api, chat_api, project_api, issues_api, upload_api):
            self.stack.enter_context(patch.object(module, "rate_limiter", self.limiter))
            app.include_router(module.router)
        app.dependency_overrides.update({
            get_auth_service: lambda: self.auth,
            require_user: lambda: self.user,
            require_trusted_origin: lambda: None,
            get_ownership_service: lambda: self.ownership,
            require_owned_repository: lambda: self.repo,
            require_owned_repository_mutation: lambda: self.repo,
        })
        self.client = self.stack.enter_context(TestClient(app))
        self.body = {"email": "test@example.com", "password": "synthetic-password-123"}

    def assert_limited(self, response):
        self.assertEqual(response.status_code, 429, response.text)
        self.assertGreaterEqual(int(response.headers["Retry-After"]), 1)
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_login_ip_limit(self):
        for i in range(5):
            body = dict(self.body, email=f"test{i}@example.com")
            self.assertEqual(self.client.post("/auth/login", json=body).status_code, 401)
        self.assert_limited(self.client.post("/auth/login", json=self.body))
        self.assertEqual(self.auth.authenticate.call_count, 5)

    def test_login_account_normalized_across_ips(self):
        def login(ip, email):
            request = Request({"type": "http", "client": (ip, 12345), "headers": []})
            return auth_api.login(auth_api.Credentials(email=email, password=self.body["password"]), request, Response(), self.auth)
        for i in range(5):
            with self.assertRaises(HTTPException) as error:
                login(f"192.0.2.{i+1}", " TEST@example.com ")
            self.assertEqual(error.exception.status_code, 401)
        with self.assertRaises(HTTPException) as error:
            login("192.0.2.100", "test@example.com")
        self.assertEqual(error.exception.status_code, 429)
        self.assertEqual(self.auth.authenticate.call_count, 5)

    def test_registration_limit(self):
        for _ in range(5):
            self.assertEqual(self.client.post("/auth/register", json=self.body).status_code, 201)
        self.assert_limited(self.client.post("/auth/register", json=self.body))
        self.assertEqual(self.auth.register.call_count, 5)

    def test_import_limit_shared(self):
        # Invalid inputs stop before any storage writes, after quota accounting.
        def zip_request():
            return self.client.post("/repository/upload", files={"file": ("bad.txt", b"test", "text/plain")})
        with patch.object(upload_api, "UploadService") as service:
            service.return_value._validate_github_url.side_effect = ValueError("Invalid URL")
            def github_request():
                return self.client.post("/repository/github", json={"repository_url": "invalid"})
            self.assertEqual(zip_request().status_code, 400)
            self.assertEqual(github_request().status_code, 400)
            self.assertEqual(zip_request().status_code, 400)
            self.assert_limited(github_request())
            self.assert_limited(zip_request())
            self.ownership.create_repository.assert_not_called()

    def test_chat_limit_and_user_isolation(self):
        body = {"repository_name": self.repo["repository_id"], "question": "test"}
        with patch.object(chat_api.agent_graph, "invoke") as graph:
            for _ in range(10):
                self.assertEqual(self.client.post("/chat", json=body).status_code, 404)
            self.assert_limited(self.client.post("/chat", json=body))
            self.user = {"user_id": "owner-b"}
            self.assertEqual(self.client.post("/chat", json=body).status_code, 404)
            graph.assert_not_called()

    def test_manual_scan_limit(self):
        url = f'/repository/{self.repo["repository_id"]}/issues/scan'
        for _ in range(3):
            self.assertEqual(self.client.post(url).status_code, 404)
        self.assert_limited(self.client.post(url))

    def test_delete_limit(self):
        url = f'/projects/{self.repo["repository_id"]}'
        for _ in range(10):
            self.assertEqual(self.client.delete(url).status_code, 404)
        self.assert_limited(self.client.delete(url))
        self.ownership.transition_status.assert_not_called()

    def test_read_limit_shared(self):
        with patch.object(project_api, "ProjectService"):
            for _ in range(60):
                self.assertEqual(self.client.get("/projects").status_code, 200)
            self.assert_limited(self.client.get(f'/projects/{self.repo["repository_id"]}'))
            self.assert_limited(self.client.get(f'/repository/{self.repo["repository_id"]}/issues'))


if __name__ == "__main__":
    unittest.main()
