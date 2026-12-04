"""Process-local request admission and persistent Gemini attempt budget."""
import asyncio
from contextlib import closing
import json
import os
import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit


def production_enabled():
    return os.getenv("REPOMIND_PRODUCTION", "false").strip().lower() == "true"


def budget_limits():
    rpm = int(os.getenv("GEMINI_APP_RPM", "0"))
    rpd = int(os.getenv("GEMINI_APP_RPD", "0"))
    if rpm < 0 or rpd < 0 or bool(rpm) != bool(rpd) or (production_enabled() and not rpm):
        raise ValueError("Configure positive Gemini application request limits.")
    return rpm, rpd


def validate_production():
    if not production_enabled():
        return
    origin = os.getenv("FRONTEND_ORIGIN", "").strip()
    parsed = urlsplit(origin)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.path or parsed.query or parsed.fragment or origin.endswith("/")):
        raise ValueError("Production FRONTEND_ORIGIN must be an exact HTTPS origin without a trailing slash.")
    if os.getenv("AUTH_LOCAL_DEV", "false").lower() != "false":
        raise ValueError("Disable AUTH_LOCAL_DEV in production.")
    if (os.getenv("LLM_PROVIDER", "").strip().lower() != "gemini"
            or os.getenv("LLM_ALLOW_CLOUD", "false").lower() != "true"
            or os.getenv("LLM_ALLOW_LOCAL_FALLBACK", "false").lower() != "false"
            or not os.getenv("GEMINI_API_KEY", "").strip()):
        raise ValueError("Production requires explicit Gemini configuration without local fallback.")
    budget_limits()


def reserve_gemini_attempt(path=None, now=None):
    """Count outbound attempts, including failed calls; rolling windows are conservative."""
    rpm, rpd = budget_limits()
    if not rpm:
        return
    if path is None:
        path = Path(__file__).resolve().parents[2] / "data" / "gemini_budget.sqlite3"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    now = time.time() if now is None else now
    try:
        with closing(sqlite3.connect(path, timeout=3)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS attempts (ts REAL NOT NULL)")
            conn.execute("CREATE INDEX IF NOT EXISTS attempts_ts ON attempts(ts)")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM attempts WHERE ts <= ?", (now-86400,))
            day = conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
            minute = conn.execute("SELECT COUNT(*) FROM attempts WHERE ts > ?", (now-60,)).fetchone()[0]
            if day >= rpd or minute >= rpm:
                raise RuntimeError("Gemini application request budget exhausted.")
            conn.execute("INSERT INTO attempts VALUES (?)", (now,))
    except sqlite3.Error:
        raise RuntimeError("Gemini application request budget unavailable.") from None


CLOUD_CONSENT_PATHS = frozenset({"/chat", "/repository/upload", "/repository/github"})
CLOUD_CONSENT_VERSION = b"v1"


def has_cloud_consent(headers):
    values = [value for name, value in headers if name.lower() == b"x-repomind-cloud-consent"]
    return values == [CLOUD_CONSENT_VERSION]


class RequestGuard:
    """Bound write request bodies before FastAPI parses multipart or JSON.

    Admission is process-local; deploy with a single backend worker. Background
    tasks that run as part of the ASGI response retain their admission slot.
    """
    def __init__(self, app, max_heavy=2, max_writes=4, json_limit=1024*1024,
                 upload_limit=52*1024*1024, body_timeout=30):
        self.app = app
        self.max_heavy = max_heavy
        self.max_writes = max_writes
        self.json_limit = json_limit
        self.upload_limit = upload_limit
        self.body_timeout = body_timeout
        self.lock = threading.Lock()
        self.heavy = 0
        self.writes = 0

    async def reject(self, send, status, detail, retry=False):
        body = json.dumps({"detail": detail}).encode()
        headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), (b"cache-control", b"no-store")]
        if retry:
            headers.append((b"retry-after", b"5"))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") not in {"POST", "PUT", "PATCH", "DELETE"}:
            return await self.app(scope, receive, send)
        path = scope.get("path", "").rstrip("/")
        if (production_enabled() and scope.get("method") == "POST"
                and path in CLOUD_CONSENT_PATHS
                and not has_cloud_consent(scope.get("headers", []))):
            return await self.reject(send, 403, "Cloud processing consent required.")
        upload = path == "/repository/upload"
        heavy = upload or path in {"/chat", "/repository/github"} or path.endswith("/issues/scan")
        limit = self.upload_limit if upload else self.json_limit
        lengths = [v for k,v in scope.get("headers", []) if k.lower() == b"content-length"]
        if lengths:
            if len(lengths) != 1 or not lengths[0].isdigit() or len(lengths[0]) > 20:
                return await self.reject(send, 400, "Invalid Content-Length.")
            if int(lengths[0]) > limit:
                return await self.reject(send, 413, "Request body too large.")
        with self.lock:
            admitted = self.writes < self.max_writes and (not heavy or self.heavy < self.max_heavy)
            if admitted:
                self.writes += 1
                self.heavy += int(heavy)
        if not admitted:
            return await self.reject(send, 503, "Server busy. Please retry shortly.", retry=True)
        try:
            with tempfile.SpooledTemporaryFile(max_size=1024*1024) as spool:
                async def read_body():
                    total = 0
                    while True:
                        msg = await receive()
                        if msg["type"] == "http.disconnect":
                            return -1
                        data = msg.get("body", b"")
                        total += len(data)
                        if total > limit:
                            return -2
                        spool.write(data)
                        if not msg.get("more_body", False):
                            return total
                try:
                    size = await asyncio.wait_for(read_body(), self.body_timeout)
                except asyncio.TimeoutError:
                    return await self.reject(send, 408, "Request body timed out.")
                if size == -1:
                    return
                if size == -2:
                    return await self.reject(send, 413, "Request body too large.")
                if lengths and int(lengths[0]) != size:
                    return await self.reject(send, 400, "Content-Length mismatch.")
                spool.seek(0)
                remaining = size
                finished = False
                async def replay():
                    nonlocal remaining, finished
                    if finished:
                        return await receive()
                    data = spool.read(min(remaining, 65536))
                    remaining -= len(data)
                    finished = remaining == 0
                    return {"type": "http.request", "body": data, "more_body": not finished}
                await self.app(scope, replay, send)
        finally:
            with self.lock:
                self.writes -= 1
                self.heavy -= int(heavy)
