import os
from pathlib import Path

from dotenv import load_dotenv

# Load backend configuration before initializing services.
BACKEND_DIR = Path(__file__).resolve().parent.parent

load_dotenv(
    dotenv_path=BACKEND_DIR / ".env",
    override=False,
)

from app.security.production_guard import RequestGuard, production_enabled, validate_production

validate_production()

from fastapi import FastAPI
from fastapi.middleware.cors import (
    CORSMiddleware,
)

import chromadb
from ollama import Client
from fastapi.responses import JSONResponse
from app.llm.llm_service import LLMService


from app.api.upload_api import (
    router as upload_router,
)

from app.api.chat_api import (
    router as chat_router,
)

from app.api.issues_api import (
    router as issues_router,
)


from app.api.project_api import (
    router as project_router,
)

from app.api.auth_api import (
    router as auth_router,
)


app = FastAPI(
    title="RepoMind AI",
    description=(
        "AI-powered repository analysis "
        "and code assistant."
    ),
    version="2.0.0-dev",
)

# =========================================
# CORS
# =========================================

frontend_origin = os.getenv("FRONTEND_ORIGIN", "").strip()

allowed_origins = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]

if production_enabled():
    allowed_origins = [frontend_origin]
elif frontend_origin:
    allowed_origins.append(frontend_origin)

# Register CORS outside the request guard so errors retain CORS headers.
app.add_middleware(RequestGuard)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Retry-After"],
)

# =========================================
# API ROUTERS
# =========================================

app.include_router(
    upload_router,
)

app.include_router(
    chat_router,
)

app.include_router(
    issues_router,
)

app.include_router(
    project_router,
)

app.include_router(
    auth_router,
)


# =========================================
# HOME
# =========================================

@app.get("/")
def home():
    return {
        "message": (
            "Welcome to RepoMind AI 🚀"
        ),
    }


# =========================================
# HEALTH CHECK
# =========================================

@app.get("/health")
def health_check():
    """
    Check repository storage and LLM provider readiness.

    Gemini readiness is configuration-based.
    No cloud generation requests are made.
    """

    health = {
        "status": "healthy",
        "version": app.version,
        "chromadb": "disconnected",
        "ollama": "not_required",
        "llm": {
            "configured_provider": None,
            "effective_provider": None,
            "cloud_allowed": False,
            "local_fallback_enabled": False,
            "gemini": {
                "status": "not_required",
                "model": None
            },
            "ollama": {
                "status": "not_required",
                "model": None
            }
        }
    }

    # Check ChromaDB without creating a collection.
    try:
        client = chromadb.PersistentClient(
            path="./chroma_db"
        )

        client.heartbeat()

        health["chromadb"] = "connected"

    except Exception:
        health["status"] = "unhealthy"

    # Read LLM configuration.
    try:
        service = LLMService()

    except (ValueError, TypeError):
        health["status"] = "unhealthy"
        health["llm"]["error"] = (
            "Invalid LLM configuration."
        )

        return JSONResponse(
            status_code=503,
            content=health
        )

    llm = health["llm"]

    llm["configured_provider"] = service.provider
    llm["cloud_allowed"] = service.allow_cloud

    llm["local_fallback_enabled"] = (
        service.provider == "auto"
        and service.allow_cloud
        and service.allow_local_fallback
    )

    llm["gemini"]["model"] = service.gemini_model
    llm["ollama"]["model"] = service.ollama_model

    # Determine the effective primary provider.
    if service.provider == "auto":
        effective_provider = (
            "gemini"
            if service.allow_cloud
            else "ollama"
        )
    else:
        effective_provider = service.provider

    llm["effective_provider"] = effective_provider

    # Check Gemini configuration.
    if effective_provider == "gemini":

        if not service.allow_cloud:
            llm["gemini"]["status"] = (
                "authorization_disabled"
            )
            health["status"] = "unhealthy"

        elif not service.gemini_api_key:
            llm["gemini"]["status"] = (
                "missing_api_key"
            )
            health["status"] = "unhealthy"

        elif not service.gemini_model:
            llm["gemini"]["status"] = (
                "missing_model"
            )
            health["status"] = "unhealthy"

        else:
            llm["gemini"]["status"] = (
                "configured_not_live_verified"
            )

    # Check Ollama only when required or enabled
    # as an automatic fallback.
    check_ollama = (
        effective_provider == "ollama"
        or llm["local_fallback_enabled"]
    )

    if check_ollama:

        try:
            ollama_client = Client(
                host=service.ollama_host,
                timeout=3.0
            )

            response = ollama_client.list()

            available_models = {
                model.model
                for model in response.models
                if model.model
            }

            health["ollama"] = "connected"

            if service.ollama_model in available_models:
                llm["ollama"]["status"] = "ready"

            else:
                llm["ollama"]["status"] = (
                    "model_not_installed"
                )

        except Exception:
            health["ollama"] = "disconnected"
            llm["ollama"]["status"] = "unavailable"

        if llm["ollama"]["status"] != "ready":

            if effective_provider == "ollama":
                health["status"] = "unhealthy"

            elif health["status"] == "healthy":
                health["status"] = "degraded"

    status_code = (
        503
        if health["status"] == "unhealthy"
        else 200
    )

    return JSONResponse(
        status_code=status_code,
        content=health
    )
