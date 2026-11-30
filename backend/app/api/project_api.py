from app.services.rate_limit_service import rate_limiter, REPOSITORY_READ, REPOSITORY_DELETE
from app.services.repository_lifecycle_service import RepositoryLifecycleService

import logging
import shutil

from pathlib import Path

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
)

from app.security.auth_dependencies import (
    require_user,
    require_trusted_origin,
)

from app.security.repository_dependencies import (
    get_ownership_service,
    require_owned_repository,
    authorize_repository,
)

from app.services.repository_ownership_service import (
    RepositoryOwnershipService,
)

from app.services.project_service import ProjectService

from app.services.upload_service import UploadService

from app.services.scan_coordinator_service import (
    ScanCoordinatorService,
)


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/projects",
    tags=["Projects"],
)



# =========================================
# PROJECT RESPONSE HELPER
# =========================================

def build_project_response(
    project: dict,
    repository: dict,
) -> dict:

    return {
        **project,
        "repository_id": repository["repository_id"],
        "repository_name": repository["repository_id"],
        "display_name": repository["display_name"],
        "source_type": repository["source_type"],
        "status": repository["status"],
        "created_at": repository["created_at"],
        "updated_at": repository["updated_at"],
    }


# =========================================
# AUTHENTICATED PROJECT HISTORY
# =========================================

@router.get("")
def get_projects(
    user: dict = Depends(require_user),
    ownership_service: RepositoryOwnershipService = Depends(
        get_ownership_service
    ),
):

    rate_limiter.check("repository-read", user["user_id"], REPOSITORY_READ)
    try:

        service = ProjectService()

        repositories = (
            ownership_service.list_repositories(
                owner_id=user["user_id"],
                ready_only=True,
            )
        )

        projects = []

        for repository in repositories:

            with RepositoryLifecycleService.operation(repository["repository_id"]):
                repository = ownership_service.get_repository(
                    owner_id=user["user_id"],
                    repository_id=repository["repository_id"],
                    ready_only=True,
                )
                if repository is None:
                    continue
                project = service.get_project(repository["repository_id"])
                if project is not None:
                    projects.append(build_project_response(project, repository))

        return {"projects": projects}

    except Exception:

        logger.exception(
            "Unable to retrieve project history."
        )

        raise HTTPException(
            status_code=500,
            detail="Unable to retrieve project history.",
        )


# =========================================
# AUTHORIZED PROJECT DETAILS
# =========================================

@router.get("/{repository_id}")
def get_project(
    repository: dict = Depends(
        require_owned_repository
    ),
    ownership_service: RepositoryOwnershipService = Depends(get_ownership_service),
):

    rate_limiter.check("repository-read", repository["owner_id"], REPOSITORY_READ)
    with RepositoryLifecycleService.operation(repository["repository_id"]):
        try:

            repository = authorize_repository(
                repository["repository_id"], {"user_id": repository["owner_id"]}, ownership_service
            )
            service = ProjectService()

            project = service.get_project(
                repository["repository_id"]
            )

            if project is None:

                raise HTTPException(
                    status_code=404,
                    detail="Repository not found.",
                )

            return build_project_response(
                project,
                repository,
            )

        except HTTPException:
            raise

        except Exception:

            logger.exception(
                "Unable to retrieve project."
            )

            raise HTTPException(
                status_code=500,
                detail="Unable to retrieve project.",
            )


# =========================================
# SOURCE FILE CLEANUP
# =========================================

def remove_repository_source(
    repository_id: str,
):

    if not RepositoryOwnershipService.is_valid_repository_id(
        repository_id
    ):

        raise ValueError(
            "Invalid repository ID."
        )

    upload_service = UploadService()

    repository_path = (
        upload_service.extracted_dir
        / repository_id
    )

    archive_path = (
        upload_service.upload_dir
        / f"{repository_id}.zip"
    )

    upload_service._validate_storage_target(
        repository_path
    )

    upload_service._validate_storage_target(
        archive_path
    )

    if repository_path.exists():

        if not repository_path.is_dir():

            raise RuntimeError(
                "Invalid repository source directory."
            )

        shutil.rmtree(repository_path)

    if archive_path.exists():

        if not archive_path.is_file():

            raise RuntimeError(
                "Invalid repository archive."
            )

        archive_path.unlink()


# =========================================
# AUTHORIZED PROJECT DELETION
# =========================================

@router.delete("/{repository_id}")
def delete_project(
    repository_id: str,
    user: dict = Depends(require_user),
    ownership_service: RepositoryOwnershipService = Depends(
        get_ownership_service
    ),
    _trusted_origin: None = Depends(
        require_trusted_origin
    ),
):

    rate_limiter.check("repository-delete", user["user_id"], REPOSITORY_DELETE)
    with RepositoryLifecycleService.operation(repository_id):

        try:

            repository = authorize_repository(
                repository_id=repository_id,
                user=user,
                ownership_service=ownership_service,
                ready_only=False,
            )

            owner_id = user["user_id"]

            status = repository["status"]

            if status not in {
                "ready",
                "deleting",
            }:

                raise HTTPException(
                    status_code=404,
                    detail="Repository not found.",
                )

            if status == "ready":

                transitioned = (
                    ownership_service.transition_status(
                        owner_id=owner_id,
                        repository_id=repository_id,
                        expected_status="ready",
                        new_status="deleting",
                    )
                )

                if not transitioned:

                    raise HTTPException(
                        status_code=409,
                        detail="Repository state changed.",
                    )

            # Prevent source cleanup while an existing
            # code-analysis scan is actively running.

            with ScanCoordinatorService._scan_lock:

                service = ProjectService()

                # Remove embeddings, lexical entries,
                # code findings and repository metadata.

                service.delete_project(
                    repository_id
                )

                # Remove the repository's extracted
                # files and original ZIP archive.

                remove_repository_source(
                    repository_id
                )

            # Remove ownership only after successful
            # completion of repository cleanup.

            deleted = ownership_service.delete_record(
                owner_id=owner_id,
                repository_id=repository_id,
            )

            if not deleted:

                raise RuntimeError(
                    "Ownership record cleanup failed."
                )

            return {
                "message": "Project deleted successfully.",
                "repository_id": repository_id,
                "repository_name": repository_id,
            }

        except HTTPException:
            raise

        except Exception:

            logger.exception(
                "Authorized project deletion failed."
            )

            raise HTTPException(
                status_code=500,
                detail=(
                    "Project cleanup could not be completed. "
                    "Please retry."
                ),
            )
