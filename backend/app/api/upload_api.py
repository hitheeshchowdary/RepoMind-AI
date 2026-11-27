
import logging

from pathlib import Path

from fastapi import (
    APIRouter,
    UploadFile,
    File,
    HTTPException,
    BackgroundTasks,
)

from pydantic import BaseModel

from app.services.upload_service import (
    UploadService,
)

from app.services.repository_service import (
    RepositoryService,
)

from app.services.analytics_service import (
    AnalyticsService,
)

from app.services.scan_coordinator_service import (
    ScanCoordinatorService,
)

from app.services.issue_storage_service import (
    IssueStorageService,
)


router = APIRouter()

logger = logging.getLogger(__name__)


# =========================================
# CODE SCAN HELPERS
# =========================================

def invalidate_previous_scan(
    repository_name: str,
):
    """
    Remove previous code scan results when
    a repository is replaced.
    """

    try:

        IssueStorageService().delete_scan(
            repository_name
        )

    except Exception:

        logger.error(
            "Unable to invalidate previous code scan."
        )


def schedule_code_scan(
    repository_path: Path,
    background_tasks: BackgroundTasks,
):
    """
    Reserve and schedule automatic static
    code analysis in the background.
    """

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

        # Scanner scheduling must not break
        # successful repository indexing.

        logger.error(
            "Unable to schedule automatic code scan."
        )


# =========================================
# RESPONSE AND REQUEST MODELS
# =========================================

class RepositoryFile(BaseModel):
    """
    Safe file information returned to the frontend.
    """

    name: str
    path: str
    language: str


class UploadResponse(BaseModel):
    """
    Response returned after repository upload
    and analysis.
    """

    message: str
    repository_name: str
    total_files: int
    languages: list[str]
    files: list[RepositoryFile]


class GitHubRepositoryRequest(BaseModel):
    """
    Request body for importing a public
    GitHub repository.
    """

    repository_url: str


# =========================================
# ZIP REPOSITORY UPLOAD
# =========================================

@router.post(
    "/repository/upload",
    response_model=UploadResponse,
)
async def upload_repository(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
):
    """
    Upload a repository ZIP file, extract it,
    analyze it, index it, and schedule
    background code analysis.
    """

    if not file.filename:

        raise HTTPException(
            status_code=400,
            detail="A file is required.",
        )

    if not file.filename.lower().endswith(
        ".zip"
    ):

        raise HTTPException(
            status_code=400,
            detail="Only ZIP files are allowed.",
        )

    try:

        # -----------------------------------------
        # Save and extract repository
        # -----------------------------------------

        upload_service = UploadService()

        destination, extract_folder = (
            upload_service.save_and_extract(file)
        )

        # -----------------------------------------
        # Invalidate previous code scan
        # -----------------------------------------

        invalidate_previous_scan(
            extract_folder.name
        )

        # -----------------------------------------
        # Analyze repository and store chunks
        # -----------------------------------------

        repository_service = (
            RepositoryService()
        )

        files = (
            repository_service.analyze_repository(
                extract_folder
            )
        )

        # -----------------------------------------
        # Build JSON-safe response
        # -----------------------------------------

        analytics_service = (
            AnalyticsService()
        )

        response = (
            analytics_service.build_response(
                repository_name=extract_folder.name,
                files=files,
            )
        )

        # -----------------------------------------
        # Schedule background code analysis
        # -----------------------------------------

        schedule_code_scan(
            extract_folder,
            background_tasks,
        )

        return response

    except ValueError as error:

        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except RuntimeError as error:

        raise HTTPException(
            status_code=500,
            detail=str(error),
        )

    except Exception:

        logger.error(
            "Repository ZIP upload failed."
        )

        raise HTTPException(
            status_code=500,
            detail="Repository upload failed.",
        )


# =========================================
# GITHUB REPOSITORY IMPORT
# =========================================

@router.post(
    "/repository/github",
    response_model=UploadResponse,
)
async def upload_github_repository(
    request: GitHubRepositoryRequest,
    background_tasks: BackgroundTasks,
):
    """
    Clone a public GitHub repository,
    analyze it, index it, and schedule
    background code analysis.
    """

    if not request.repository_url.strip():

        raise HTTPException(
            status_code=400,
            detail="GitHub repository URL is required.",
        )

    try:

        # -----------------------------------------
        # Clone GitHub repository
        # -----------------------------------------

        upload_service = UploadService()

        extract_folder = (
            upload_service.clone_github_repository(
                request.repository_url
            )
        )

        # -----------------------------------------
        # Invalidate previous code scan
        # -----------------------------------------

        invalidate_previous_scan(
            extract_folder.name
        )

        # -----------------------------------------
        # Analyze repository and store chunks
        # -----------------------------------------

        repository_service = (
            RepositoryService()
        )

        files = (
            repository_service.analyze_repository(
                extract_folder
            )
        )

        # -----------------------------------------
        # Build JSON-safe response
        # -----------------------------------------

        analytics_service = (
            AnalyticsService()
        )

        response = (
            analytics_service.build_response(
                repository_name=extract_folder.name,
                files=files,
            )
        )

        # -----------------------------------------
        # Schedule background code analysis
        # -----------------------------------------

        schedule_code_scan(
            extract_folder,
            background_tasks,
        )

        return response

    except ValueError as error:

        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except RuntimeError as error:

        raise HTTPException(
            status_code=500,
            detail=str(error),
        )

    except Exception:

        logger.error(
            "GitHub repository import failed."
        )

        raise HTTPException(
            status_code=500,
            detail="GitHub repository import failed.",
        )
