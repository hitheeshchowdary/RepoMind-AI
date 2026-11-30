from app.services.rate_limit_service import rate_limiter, REPOSITORY_READ, REPOSITORY_SCAN
from app.services.repository_lifecycle_service import RepositoryLifecycleService

import logging

from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
)

from app.security.repository_dependencies import (
    authorize_repository,
    get_ownership_service,
    require_owned_repository,
    require_owned_repository_mutation,
)

from app.models.code_issue import (
    RepositoryScanResult,
)

from app.services.issue_storage_service import (
    IssueStorageService,
)

from app.services.scan_coordinator_service import (
    ScanCoordinatorService,
)

from app.services.repository_metadata_service import (
    RepositoryMetadataService,
)

from app.services.repository_ownership_service import (
    RepositoryOwnershipService,
)

from app.services.upload_service import (
    UploadService,
)


logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/repository",
    tags=["Code Issues"],
)


# =========================================
# VALIDATE AUTHORIZED REPOSITORY SOURCE
# =========================================

def validate_repository(
    repository_id: str,
) -> Path:

    if not RepositoryOwnershipService.is_valid_repository_id(
        repository_id
    ):

        raise HTTPException(
            status_code=404,
            detail="Repository not found.",
        )

    metadata_service = (
        RepositoryMetadataService()
    )

    repository = metadata_service.get_repository(
        repository_id
    )

    if repository is None:

        raise HTTPException(
            status_code=404,
            detail="Repository not found.",
        )

    upload_service = UploadService()

    extracted_root = (
        upload_service.extracted_dir.resolve()
    )

    candidate = (
        upload_service.extracted_dir
        / repository_id
    )

    try:

        upload_service._validate_storage_target(
            candidate
        )

    except ValueError:

        raise HTTPException(
            status_code=404,
            detail="Repository source files are unavailable.",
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


# =========================================
# AUTHORIZED CODE ISSUE RESULTS
# =========================================

@router.get(
    "/{repository_id}/issues",
    response_model=RepositoryScanResult,
)
def get_repository_issues(
    repository: dict = Depends(
        require_owned_repository
    ),
    ownership_service: RepositoryOwnershipService = Depends(get_ownership_service),
):

    rate_limiter.check("repository-read", repository["owner_id"], REPOSITORY_READ)
    with RepositoryLifecycleService.operation(repository["repository_id"]):
        repository = authorize_repository(
            repository["repository_id"], {"user_id": repository["owner_id"]}, ownership_service
        )
        repository_id = repository["repository_id"]

        validate_repository(repository_id)

        try:

            storage = IssueStorageService()

            result = storage.get_scan(
                repository_id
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

            logger.exception(
                "Unable to retrieve code scan."
            )

            raise HTTPException(
                status_code=500,
                detail="Unable to retrieve code issues.",
            )


# =========================================
# AUTHORIZED CODE ANALYSIS
# =========================================

@router.post(
    "/{repository_id}/issues/scan",
    response_model=RepositoryScanResult,
    status_code=202,
)
def scan_repository_issues(
    background_tasks: BackgroundTasks,
    repository: dict = Depends(
        require_owned_repository_mutation
    ),
    ownership_service: RepositoryOwnershipService = Depends(get_ownership_service),
):

    rate_limiter.check("repository-scan", repository["owner_id"], REPOSITORY_SCAN)
    with RepositoryLifecycleService.operation(repository["repository_id"]):
        repository = authorize_repository(
            repository["repository_id"], {"user_id": repository["owner_id"]}, ownership_service
        )
        repository_id = repository["repository_id"]

        repository_path = validate_repository(
            repository_id
        )

        try:

            coordinator = ScanCoordinatorService()

            result = coordinator.reserve_scan(
                repository_id
            )

            if result is None:

                raise HTTPException(
                    status_code=409,
                    detail=(
                        "A code scan is already pending "
                        "or running."
                    ),
                )

            background_tasks.add_task(
                coordinator.run_scan,
                repository_id,
                repository_path,
                result.scan_id,
            )

            return result

        except HTTPException:
            raise

        except Exception:

            logger.exception(
                "Unable to schedule code scan."
            )

            raise HTTPException(
                status_code=500,
                detail="Unable to schedule code analysis.",
            )
