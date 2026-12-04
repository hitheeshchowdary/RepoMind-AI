import os
import unittest
from unittest.mock import patch

from app.security.production_guard import RequestGuard, has_cloud_consent


class CloudConsentTests(unittest.IsolatedAsyncioTestCase):
    async def request(self, path, method="POST", headers=(), production=True):
        sent = []
        called = []
        async def downstream(scope, receive, send):
            called.append(True)
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}
        async def send(message):
            sent.append(message)
        with patch.dict(os.environ, {"REPOMIND_PRODUCTION": str(production).lower()}):
            await RequestGuard(downstream)({"type": "http", "method": method, "path": path, "headers": list(headers)}, receive, send)
        return sent[0]["status"], bool(called)

    async def test_all_protected_paths_require_consent(self):
        for path in ("/chat", "/repository/upload", "/repository/github", "/chat/"):
            with self.subTest(path=path):
                self.assertEqual(await self.request(path), (403, False))

    async def test_valid_consent_passes_to_app(self):
        for path in ("/chat", "/repository/upload", "/repository/github"):
            self.assertEqual(await self.request(path, headers=[(b"x-repomind-cloud-consent", b"v1")]), (200, True))

    async def test_invalid_or_duplicate_consent(self):
        for headers in ([(b"x-repomind-cloud-consent", b"v0")], [(b"x-repomind-cloud-consent", b"v1")]*2):
            self.assertFalse(has_cloud_consent(headers))
            self.assertEqual(await self.request("/chat", headers=headers), (403, False))

    async def test_local_compatibility(self):
        self.assertEqual(await self.request("/chat", production=False), (200, True))

    async def test_unrelated_requests_unaffected(self):
        self.assertEqual(await self.request("/auth/login"), (200, True))
        self.assertEqual(await self.request("/chat/history/repo_example", method="DELETE"), (200, True))
        self.assertEqual(await self.request("/health", method="GET"), (200, True))
