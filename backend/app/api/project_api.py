
import logging

from fastapi import APIRouter, HTTPException

from app.services.project_service import ProjectService


logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/projects",
    tags=["Projects"],
)


@router.get("")
def get_projects():
    """
    Return all previously indexed projects.
    """

    try:
        service = ProjectService()

        return {
            "projects": service.get_projects(),
        }

    except Exception:
        logger.exception(
            "Unable to retrieve project history."
        )

        raise HTTPException(
            status_code=500,
            detail="Unable to retrieve project history.",
        )


@router.get("/{repository_name}")
def get_project(repository_name: str):
    """
    Return one indexed project.
    """

    try:
        service = ProjectService()

        project = service.get_project(
            repository_name
        )

        if project is None:
            raise HTTPException(
                status_code=404,
                detail="Project not found.",
            )

        return project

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


@router.delete("/{repository_name}")
def delete_project(repository_name: str):
    """
    Remove a repository from indexed project history.
    """

    try:
        service = ProjectService()

        deleted = service.delete_project(
            repository_name
        )

        if not deleted:
            raise HTTPException(
                status_code=404,
                detail="Project not found.",
            )

        return {
            "message": "Project deleted successfully.",
            "repository_name": repository_name,
        }

    except HTTPException:
        raise

    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid repository name.",
        )

    except Exception:
        logger.exception(
            "Project deletion failed."
        )

        raise HTTPException(
            status_code=500,
            detail=(
                "Project cleanup could not be completed."
            ),
        )
