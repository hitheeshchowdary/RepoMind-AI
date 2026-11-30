from app.services.rate_limit_service import rate_limiter, REPOSITORY_IMPORT
from app.services.repository_lifecycle_service import RepositoryLifecycleService

import logging
import re

from app.services.issue_storage_service import IssueStorageService
from app.services.lexical_search_service import LexicalSearchService
from app.vectorstore.chroma_service import ChromaService

from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    UploadFile,
)

from pydantic import BaseModel, Field

from app.security.auth_dependencies import (
    require_user,
    require_trusted_origin,
)

from app.security.repository_dependencies import (
    get_ownership_service,
)

from app.services.repository_ownership_service import (
    RepositoryOwnershipService,
)

from app.services.upload_service import (
    UploadService,
)

from app.services.repository_service import (
    RepositoryService,
)

from app.services.repository_metadata_service import (
    RepositoryMetadataService,
)

from app.services.analytics_service import (
    AnalyticsService,
)

from app.services.scan_coordinator_service import (
    ScanCoordinatorService,
)


router = APIRouter()

logger = logging.getLogger(__name__)


# =========================================
# RESPONSE AND REQUEST MODELS
# =========================================

class RepositoryFile(BaseModel):

    name: str
    path: str
    language: str


class UploadResponse(BaseModel):

    message: str
    repository_id: str
    repository_name: str
    display_name: str
    total_files: int
    languages: list[str]
    files: list[RepositoryFile]


class GitHubRepositoryRequest(BaseModel):

    repository_url: str = Field(
        ...,
        min_length=1,
        max_length=500,
    )


# =========================================
# CODE SCAN SCHEDULING
# =========================================

def schedule_code_scan(
    repository_path: Path,
    background_tasks: BackgroundTasks,
):

    try:

        coordinator = ScanCoordinatorService()

        result = coordinator.reserve_scan(
            repository_name=repository_path.name,
            replace=True,
        )

        if result is not None:

            background_tasks.add_task(
                coordinator.run_scan,
                repository_path.name,
                repository_path.resolve(),
                result.scan_id,
            )

    except Exception:

        logger.error(
            "Unable to schedule automatic code scan."
        )


# =========================================
# REPOSITORY LIFECYCLE HELPERS
# =========================================

def mark_repository_failed(
    ownership_service: RepositoryOwnershipService,
    owner_id: str,
    repository_id: str,
):

    try:

        ownership_service.transition_status(
            owner_id=owner_id,
            repository_id=repository_id,
            expected_status="indexing",
            new_status="failed",
        )

    except Exception:

        logger.error(
            "Unable to update failed repository status."
        )


def ensure_metadata_available(
    repository_id: str,
):

    # Never overwrite or clean up pre-existing data under a colliding ID.
    metadata_service = RepositoryMetadataService()
    dense = ChromaService()
    if (
        metadata_service.get_repository(repository_id) is not None
        or dense.collection.get(
            where={"repository_name": repository_id}, include=[]
        )["ids"]
        or LexicalSearchService().count_chunks(repository_id)
        or IssueStorageService().get_scan(repository_id) is not None
    ):
        raise RuntimeError("Repository identity already exists.")


def cleanup_failed_import(repository_id: str) -> bool:
    """Remove only data belonging to a successfully published new ID."""
    from app.api.project_api import remove_repository_source

    if not RepositoryOwnershipService.is_valid_repository_id(repository_id):
        raise ValueError("Invalid repository ID.")

    operations = (
        ("dense", lambda: ChromaService().delete_repository_chunks(repository_id)),
        ("lexical", lambda: LexicalSearchService().delete_repository(repository_id)),
        ("issues", lambda: IssueStorageService().delete_scan(repository_id)),
        ("metadata", lambda: RepositoryMetadataService().delete_repository(repository_id)),
        ("source", lambda: remove_repository_source(repository_id)),
    )
    success = True
    for label, operation in operations:
        try:
            operation()
        except Exception:
            success = False
            logger.exception("Failed import cleanup incomplete: %s", label)
    return success


def complete_repository_import(
    repository_path: Path,
    repository: dict,
    ownership_service: RepositoryOwnershipService,
    background_tasks: BackgroundTasks,
):

    repository_id = repository["repository_id"]
    with RepositoryLifecycleService.operation(repository_id):
        owner_id = repository["owner_id"]

        if repository_path.name != repository_id:

            raise RuntimeError(
                "Repository storage identity mismatch."
            )

        repository_service = RepositoryService()

        files = repository_service.analyze_repository(
            repository_path
        )

        if not files:

            raise ValueError(
                "No supported repository files were found."
            )

        analytics_service = AnalyticsService()

        response = analytics_service.build_response(
            repository_name=repository_id,
            files=files,
        )

        response["repository_id"] = repository_id

        response["display_name"] = repository[
            "display_name"
        ]

        validated_response = UploadResponse(
            **response
        )

        updated = ownership_service.transition_status(
            owner_id=owner_id,
            repository_id=repository_id,
            expected_status="indexing",
            new_status="ready",
        )

        if not updated:

            raise RuntimeError(
                "Repository status transition failed."
            )

        schedule_code_scan(
            repository_path,
            background_tasks,
        )

        return validated_response


# =========================================
# AUTHENTICATED ZIP UPLOAD
# =========================================

@router.post(
    "/repository/upload",
    response_model=UploadResponse,
)
def upload_repository(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    user: dict = Depends(require_user),
    ownership_service: RepositoryOwnershipService = Depends(
        get_ownership_service
    ),
    _trusted_origin: None = Depends(
        require_trusted_origin
    ),
):

    rate_limiter.check("repository-import", user["user_id"], REPOSITORY_IMPORT)
    repository = None

    try:

        filename = file.filename or ""

        if not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._ -]*\.zip",
            filename,
            re.IGNORECASE,
        ):

            raise ValueError(
                "Invalid ZIP filename."
            )

        display_name = Path(filename).stem

        upload_service = UploadService()

        upload_service._validate_repository_name(
            display_name
        )

        repository = ownership_service.create_repository(
            owner_id=user["user_id"],
            display_name=display_name,
            source_type="zip",
        )

        repository_id = repository["repository_id"]

        with RepositoryLifecycleService.operation(repository_id):
            ensure_metadata_available(
                repository_id
            )

            _, extract_folder = (
                upload_service.save_and_extract(
                    file,
                    repository_id=repository_id,
                )
            )

            try:
                return complete_repository_import(
                    repository_path=extract_folder,
                    repository=repository,
                    ownership_service=ownership_service,
                    background_tasks=background_tasks,
                )
            except Exception:
                # Storage publication succeeded; no pre-existing ID was accepted.
                # Only clean an import that is still unpublished to users.
                current = ownership_service.get_repository(
                    owner_id=user["user_id"],
                    repository_id=repository_id,
                    ready_only=False,
                )
                if current is not None and current["status"] == "indexing":
                    cleanup_failed_import(repository_id)
                    mark_repository_failed(ownership_service, user["user_id"], repository_id)
                raise

    except ValueError as error:

        if repository is not None:

            mark_repository_failed(
                ownership_service,
                user["user_id"],
                repository["repository_id"],
            )

        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except Exception:

        if repository is not None:

            mark_repository_failed(
                ownership_service,
                user["user_id"],
                repository["repository_id"],
            )

        logger.error(
            "Authenticated ZIP import failed."
        )

        raise HTTPException(
            status_code=500,
            detail="Repository upload failed.",
        )


# =========================================
# AUTHENTICATED GITHUB IMPORT
# =========================================

@router.post(
    "/repository/github",
    response_model=UploadResponse,
)
def upload_github_repository(
    request: GitHubRepositoryRequest,
    background_tasks: BackgroundTasks,
    user: dict = Depends(require_user),
    ownership_service: RepositoryOwnershipService = Depends(
        get_ownership_service
    ),
    _trusted_origin: None = Depends(
        require_trusted_origin
    ),
):

    rate_limiter.check("repository-import", user["user_id"], REPOSITORY_IMPORT)
    repository = None

    try:

        upload_service = UploadService()

        _, display_name = (
            upload_service._validate_github_url(
                request.repository_url
            )
        )

        repository = ownership_service.create_repository(
            owner_id=user["user_id"],
            display_name=display_name,
            source_type="github",
        )

        repository_id = repository["repository_id"]

        with RepositoryLifecycleService.operation(repository_id):
            ensure_metadata_available(
                repository_id
            )

            extract_folder = (
                upload_service.clone_github_repository(
                    request.repository_url,
                    repository_id=repository_id,
                )
            )

            try:
                return complete_repository_import(
                    repository_path=extract_folder,
                    repository=repository,
                    ownership_service=ownership_service,
                    background_tasks=background_tasks,
                )
            except Exception:
                # Storage publication succeeded; no pre-existing ID was accepted.
                # Only clean an import that is still unpublished to users.
                current = ownership_service.get_repository(
                    owner_id=user["user_id"],
                    repository_id=repository_id,
                    ready_only=False,
                )
                if current is not None and current["status"] == "indexing":
                    cleanup_failed_import(repository_id)
                    mark_repository_failed(ownership_service, user["user_id"], repository_id)
                raise

    except ValueError as error:

        if repository is not None:

            mark_repository_failed(
                ownership_service,
                user["user_id"],
                repository["repository_id"],
            )

        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except Exception:

        if repository is not None:

            mark_repository_failed(
                ownership_service,
                user["user_id"],
                repository["repository_id"],
            )

        logger.error(
            "Authenticated GitHub import failed."
        )

        raise HTTPException(
            status_code=500,
            detail="GitHub repository import failed.",
        )
