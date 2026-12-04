import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app.security.production_guard import RequestGuard, reserve_gemini_attempt, validate_production


class ProductionGuardTests(unittest.IsolatedAsyncioTestCase):
    async def invoke(self, guard, bodies, headers=(), path="/chat"):
        messages = iter(bodies)
        sent = []
        async def receive():
            return next(messages)
        async def send(msg):
            sent.append(msg)
        await guard({"type":"http", "method":"POST", "path":path, "headers":list(headers)}, receive, send)
        return sent

    async def test_declared_oversize(self):
        async def forbidden(*args):
            self.fail("Downstream must not run")
        result = await self.invoke(RequestGuard(forbidden, json_limit=4), [], [(b"content-length", b"5")])
        self.assertEqual(result[0]["status"], 413)

    async def test_streamed_oversize(self):
        async def forbidden(*args):
            self.fail("Downstream must not run")
        result = await self.invoke(RequestGuard(forbidden, json_limit=4), [{"type":"http.request","body":b"abc","more_body":True},{"type":"http.request","body":b"de"}])
        self.assertEqual(result[0]["status"], 413)

    async def test_body_replayed(self):
        async def app(scope, receive, send):
            msg = await receive()
            self.assertEqual(msg["body"], b"abcde")
            self.assertFalse(msg["more_body"])
            await send({"type":"http.response.start", "status":200,"headers":[]})
        result = await self.invoke(RequestGuard(app), [{"type":"http.request","body":b"abc","more_body":True},{"type":"http.request","body":b"de"}])
        self.assertEqual(result[0]["status"],200)

    async def test_concurrency_and_release(self):
        started, release = asyncio.Event(), asyncio.Event()
        async def app(scope, receive, send):
            started.set()
            await release.wait()
        guard = RequestGuard(app,max_heavy=1)
        body = [{"type":"http.request","body":b""}]
        task = asyncio.create_task(self.invoke(guard,body))
        await started.wait()
        result = await self.invoke(guard,body)
        self.assertEqual(result[0]["status"],503)
        release.set()
        await task
        self.assertEqual(guard.heavy,0)
        self.assertEqual(guard.writes,0)

    async def test_disconnect_releases(self):
        async def forbidden(*args):
            self.fail("Downstream must not run")
        guard = RequestGuard(forbidden)
        await self.invoke(guard,[{"type":"http.disconnect"}])
        self.assertEqual(guard.writes,0)

    async def test_persistent_budget(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,{"GEMINI_APP_RPM":"1","GEMINI_APP_RPD":"2","REPOMIND_PRODUCTION":"false"}):
            path=Path(temp)/"budget.sqlite3"
            reserve_gemini_attempt(path,now=100000)
            with self.assertRaises(RuntimeError):
                reserve_gemini_attempt(path,now=100001)
            reserve_gemini_attempt(path,now=100061)
            with self.assertRaises(RuntimeError):
                reserve_gemini_attempt(path,now=100122)
            reserve_gemini_attempt(path,now=186500)

    async def test_production_requires_https(self):
        with patch.dict(os.environ,{"REPOMIND_PRODUCTION":"true","FRONTEND_ORIGIN":"http://localhost:5173"}):
            with self.assertRaises(ValueError):
                validate_production()
