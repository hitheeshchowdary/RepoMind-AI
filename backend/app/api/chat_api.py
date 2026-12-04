from app.services.rate_limit_service import rate_limiter, REPOSITORY_CHAT, REPOSITORY_READ
from app.services.repository_lifecycle_service import RepositoryLifecycleService

import logging

from fastapi import (
    APIRouter,
    Response,
    Depends,
    HTTPException,
)

from pydantic import BaseModel, Field

from app.agents.graph import agent_graph

from app.security.auth_dependencies import (
    require_user,
    require_trusted_origin,
)

from app.security.repository_dependencies import (
    authorize_repository,
    get_ownership_service,
)

from app.services.repository_ownership_service import (
    RepositoryOwnershipService,
)


router = APIRouter()

logger = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    """Request model for repository chat."""

    repository_name: str = Field(
        ...,
        min_length=1,
        max_length=200,
        description="Internal repository identifier.",
    )

    question: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="Question about the repository.",
    )

    top_k: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Number of repository chunks to retrieve.",
    )


class Source(BaseModel):
    """Source evidence used to generate the answer."""

    file: str
    path: str

    relevance: float | None = None
    evidence_id: str | None = None
    chunk_id: str | None = None
    relative_path: str | None = None

    start_line: int | None = Field(
        default=None,
        ge=1,
    )

    end_line: int | None = Field(
        default=None,
        ge=1,
    )


class ChatResponse(BaseModel):

    answer: str
    sources: list[Source]


@router.post(
    "/chat",
    response_model=ChatResponse,
)
def chat(
    request: ChatRequest,
    user: dict = Depends(require_user),
    ownership_service: RepositoryOwnershipService = Depends(
        get_ownership_service
    ),
    _trusted_origin: None = Depends(
        require_trusted_origin
    ),
):
    """
    Answer questions using only a repository
    owned by the authenticated user.
    """

    rate_limiter.check("repository-chat", user["user_id"], REPOSITORY_CHAT)
    with RepositoryLifecycleService.operation(request.repository_name):
        repository = authorize_repository(
            repository_id=request.repository_name,
            user=user,
            ownership_service=ownership_service,
            ready_only=True,
        )

        if not request.question.strip():

            raise HTTPException(
                status_code=400,
                detail="Question cannot be empty.",
            )

        try:

            result = agent_graph.invoke(
                {
                    "repository_name": repository[
                        "repository_id"
                    ],
                    "question": request.question.strip(),
                    "top_k": request.top_k,
                }
            )

            response = ChatResponse.model_validate({
                "answer": result.get(
                    "answer",
                    "I couldn't find enough information "
                    "in the repository.",
                ),
                "sources": result.get(
                    "sources",
                    [],
                ),
            }).model_dump(mode="json")
            ownership_service.save_chat_turn(
                user["user_id"], repository["repository_id"], request.question.strip(), response
            )
            return response

        except ValueError:

            logger.warning(
                "Repository chat request failed validation."
            )

            raise HTTPException(
                status_code=400,
                detail="Unable to process the question.",
            )

        except RuntimeError:

            logger.error(
                "Repository question processing unavailable."
            )

            raise HTTPException(
                status_code=503,
                detail=(
                    "The AI service is temporarily unavailable. "
                    "Please try again."
                ),
            )

        except Exception:

            logger.exception(
                "Repository chat processing failed."
            )

            raise HTTPException(
                status_code=500,
                detail="Unable to generate a repository answer.",
            )


@router.get("/chat/history/{repository_id}")
def get_chat_history(
    repository_id: str,
    response: Response,
    user: dict = Depends(require_user),
    ownership_service: RepositoryOwnershipService = Depends(get_ownership_service),
):
    rate_limiter.check("repository-read", user["user_id"], REPOSITORY_READ)
    with RepositoryLifecycleService.operation(repository_id):
        authorize_repository(repository_id, user, ownership_service, ready_only=True)
        try:
            turns = ownership_service.get_chat_history(user["user_id"], repository_id)
        except LookupError:
            raise HTTPException(status_code=404, detail="Repository not found.")
        response.headers["Cache-Control"] = "no-store"
        return {"turns": turns}


@router.delete("/chat/history/{repository_id}")
def clear_chat_history(
    repository_id: str,
    response: Response,
    user: dict = Depends(require_user),
    ownership_service: RepositoryOwnershipService = Depends(get_ownership_service),
    _trusted_origin: None = Depends(require_trusted_origin),
):
    rate_limiter.check("repository-chat", user["user_id"], REPOSITORY_CHAT)
    with RepositoryLifecycleService.operation(repository_id):
        authorize_repository(repository_id, user, ownership_service, ready_only=True)
        try:
            ownership_service.clear_chat_history(user["user_id"], repository_id)
        except LookupError:
            raise HTTPException(status_code=404, detail="Repository not found.")
        response.headers["Cache-Control"] = "no-store"
        return {"cleared": True}
