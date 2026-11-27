
import logging

from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    HTTPException,
)

from app.models.code_issue import RepositoryScanResult

from app.services.issue_storage_service import (
    IssueStorageService,
)

from app.services.scan_coordinator_service import (
    ScanCoordinatorService,
)

from app.services.repository_metadata_service import (
    RepositoryMetadataService,
)


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/repository",
    tags=["Code Issues"],
)


def validate_repository(repository_name: str) -> Path:

    if (
        not repository_name.strip()
        or len(repository_name) > 200
        or repository_name in {".", ".."}
        or "/" in repository_name
        or "\\" in repository_name
        or ":" in repository_name
    ):
        raise HTTPException(
            status_code=400,
            detail="Invalid repository name.",
        )

    metadata_service = RepositoryMetadataService()

    repository = metadata_service.get_repository(
        repository_name
    )

    if repository is None:
        raise HTTPException(
            status_code=404,
            detail="Repository not found.",
        )

    extracted_root = (
        Path(__file__).resolve().parents[2]
        / "uploads"
        / "extracted"
    ).resolve()

    candidate = extracted_root / repository_name

    if candidate.is_symlink() or (
        hasattr(candidate, "is_junction")
        and candidate.is_junction()
    ):
        raise HTTPException(
            status_code=400,
            detail="Invalid repository directory.",
        )

    repository_path = candidate.resolve()

    if (
        repository_path.parent != extracted_root
        or not repository_path.is_dir()
    ):
        raise HTTPException(
            status_code=404,
            detail="Repository source files are unavailable.",
        )

    return repository_path


@router.get(
    "/{repository_name}/issues",
    response_model=RepositoryScanResult,
)
def get_repository_issues(
    repository_name: str,
):

    validate_repository(repository_name)

    try:

        storage = IssueStorageService()

        result = storage.get_scan(
            repository_name
        )

        if result is None:
            raise HTTPException(
                status_code=404,
                detail="No code scan is available.",
            )

        return result

    except HTTPException:
        raise

    except Exception:

        logger.error(
            "Unable to retrieve code scan."
        )

        raise HTTPException(
            status_code=500,
            detail="Unable to retrieve code issues.",
        )


@router.post(
    "/{repository_name}/issues/scan",
    response_model=RepositoryScanResult,
    status_code=202,
)
def scan_repository_issues(
    repository_name: str,
    background_tasks: BackgroundTasks,
):

    repository_path = validate_repository(
        repository_name
    )

    try:

        coordinator = ScanCoordinatorService()

        result = coordinator.reserve_scan(
            repository_name
        )

        if result is None:
            raise HTTPException(
                status_code=409,
                detail="A code scan is already pending or running.",
            )

        background_tasks.add_task(
            coordinator.run_scan,
            repository_name,
            repository_path,
            result.scan_id,
        )

        return result

    except HTTPException:
        raise

    except Exception:

        logger.error(
            "Unable to schedule code scan."
        )

        raise HTTPException(
            status_code=500,
            detail="Unable to schedule code analysis.",
        )
