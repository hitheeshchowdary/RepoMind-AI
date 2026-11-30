
import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.auth_api import router

from app.security.auth_dependencies import (
    get_auth_service,
    COOKIE_NAME,
)

from app.services.auth_service import AuthService

from app.services.rate_limit_service import RateLimitService


class TestAuthAPI(unittest.TestCase):

    def setUp(self):

        # Isolate rate-limiter state for every test.
        limiter_patch = patch(
            "app.api.auth_api.rate_limiter",
            RateLimitService(),
        )

        limiter_patch.start()
        self.addCleanup(limiter_patch.stop)

        # Create an independent authentication database.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)

        self.service = AuthService(
            Path(tmp.name) / "auth.sqlite3"
        )

        # Create an isolated FastAPI application.
        self.app = FastAPI()
        self.app.include_router(router)

        self.app.dependency_overrides[
            get_auth_service
        ] = lambda: self.service

        # Configure local development authentication.
        env = patch.dict(
            os.environ,
            {
                "AUTH_LOCAL_DEV": "true",
                "FRONTEND_ORIGIN": "",
            },
        )

        env.start()
        self.addCleanup(env.stop)

        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

        self.origin = {
            "Origin": "http://localhost:5173"
        }

        self.body = {
            "email": "test@example.com",
            "password": "example-pass-123",
        }

    def register(self):

        return self.client.post(
            "/auth/register",
            json=self.body,
            headers=self.origin,
        )

    def login(self):

        registration = self.register()

        self.assertEqual(
            registration.status_code,
            201,
            registration.text,
        )

        return self.client.post(
            "/auth/login",
            json=self.body,
            headers=self.origin,
        )

    def test_register(self):

        r = self.register()

        self.assertEqual(
            r.status_code,
            201,
            r.text,
        )

        self.assertEqual(
            set(r.json()),
            {
                "user_id",
                "email",
                "created_at",
            },
        )

        self.assertEqual(
            r.headers["cache-control"],
            "no-store",
        )

    def test_duplicate(self):

        first = self.register()

        self.assertEqual(
            first.status_code,
            201,
            first.text,
        )

        self.assertEqual(
            self.register().status_code,
            409,
        )

    def test_login_cookie(self):

        r = self.login()

        self.assertEqual(
            r.status_code,
            200,
            r.text,
        )

        self.assertIn(
            "HttpOnly",
            r.headers["set-cookie"],
        )

        self.assertIn(
            "SameSite=strict",
            r.headers["set-cookie"],
        )

        self.assertIn(
            "Max-Age=86400",
            r.headers["set-cookie"],
        )

        self.assertNotIn(
            "token",
            r.json(),
        )

    def test_me(self):

        login_response = self.login()

        self.assertEqual(
            login_response.status_code,
            200,
            login_response.text,
        )

        response = self.client.get(
            "/auth/me"
        )

        self.assertEqual(
            response.status_code,
            200,
            response.text,
        )

        self.assertEqual(
            response.json()["email"],
            self.body["email"],
        )

    def test_unauthenticated(self):

        self.assertEqual(
            self.client.get(
                "/auth/me"
            ).status_code,
            401,
        )

    def test_invalid_login(self):

        r = self.client.post(
            "/auth/login",
            json=self.body,
            headers=self.origin,
        )

        self.assertEqual(
            r.status_code,
            401,
        )

        self.assertNotIn(
            "set-cookie",
            r.headers,
        )

    def test_logout_revokes(self):

        login_response = self.login()

        self.assertEqual(
            login_response.status_code,
            200,
            login_response.text,
        )

        token = self.client.cookies.get(
            COOKIE_NAME
        )

        self.assertIsNotNone(token)

        self.assertEqual(
            self.client.post(
                "/auth/logout",
                headers=self.origin,
            ).status_code,
            200,
        )

        self.assertIsNone(
            self.service.get_session_user(token)
        )

        self.assertEqual(
            self.client.get(
                "/auth/me"
            ).status_code,
            401,
        )

    def test_origin_rejection(self):

        for path in (
            "register",
            "login",
            "logout",
        ):

            for headers in (
                {},
                {"Origin": "https://evil.example"},
                {"Origin": "null"},
            ):

                with self.subTest(
                    path=path,
                    headers=headers,
                ):

                    self.assertEqual(
                        self.client.post(
                            "/auth/" + path,
                            json=self.body,
                            headers=headers,
                        ).status_code,
                        403,
                    )

    def test_validation_redacts_password(self):

        r = self.client.post(
            "/auth/login",
            json={
                "email": "a",
                "password": "secret",
            },
            headers=self.origin,
        )

        self.assertEqual(
            r.status_code,
            422,
        )

        self.assertNotIn(
            "secret",
            r.text,
        )

    def test_rotation(self):

        first_login = self.login()

        self.assertEqual(
            first_login.status_code,
            200,
            first_login.text,
        )

        old = self.client.cookies.get(
            COOKIE_NAME
        )

        self.assertIsNotNone(old)

        second_login = self.client.post(
            "/auth/login",
            json=self.body,
            headers=self.origin,
        )

        self.assertEqual(
            second_login.status_code,
            200,
            second_login.text,
        )

        new = self.client.cookies.get(
            COOKIE_NAME
        )

        self.assertIsNotNone(new)

        self.assertNotEqual(
            old,
            new,
        )

        self.assertIsNone(
            self.service.get_session_user(old)
        )

        self.assertIsNotNone(
            self.service.get_session_user(new)
        )

    def test_secure_default(self):

        with patch.dict(
            os.environ,
            {
                "AUTH_LOCAL_DEV": "false",
                "FRONTEND_ORIGIN": "https://example.com",
            },
        ):

            # Local origin must be rejected in production.
            rejected = self.register()

            self.assertEqual(
                rejected.status_code,
                403,
            )

            headers = {
                "Origin": "https://example.com"
            }

            registration = self.client.post(
                "/auth/register",
                json=self.body,
                headers=headers,
            )

            self.assertEqual(
                registration.status_code,
                201,
                registration.text,
            )

            r = self.client.post(
                "/auth/login",
                json=self.body,
                headers=headers,
            )

            self.assertEqual(
                r.status_code,
                200,
                r.text,
            )

            self.assertIn(
                "Secure",
                r.headers["set-cookie"],
            )

    def test_logout_csrf(self):

        login_response = self.login()

        self.assertEqual(
            login_response.status_code,
            200,
            login_response.text,
        )

        self.assertEqual(
            self.client.post(
                "/auth/logout",
                headers={
                    "Origin": "https://evil.example"
                },
            ).status_code,
            403,
        )

        self.assertEqual(
            self.client.get(
                "/auth/me"
            ).status_code,
            200,
        )


if __name__ == "__main__":
    unittest.main()
