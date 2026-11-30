
"""Reusable repository authorization dependencies."""

from fastapi import Depends, HTTPException

from app.security.auth_dependencies import (
    get_auth_service,
    require_user,
    require_trusted_origin,
)

from app.services.auth_service import AuthService

from app.services.repository_ownership_service import (
    RepositoryOwnershipService,
)


def get_ownership_service(
    auth_service: AuthService = Depends(
        get_auth_service
    ),
) -> RepositoryOwnershipService:
    """
    Use the same authentication database for
    repository ownership validation.
    """

    return RepositoryOwnershipService(
        auth_service=auth_service
    )


def authorize_repository(
    repository_id: str,
    user: dict,
    ownership_service: RepositoryOwnershipService,
    *,
    ready_only: bool = True,
) -> dict:
    """
    Authorize a repository using the authenticated
    user's identity.

    Missing and unauthorized repositories return
    the same response.
    """

    repository = ownership_service.get_repository(
        owner_id=user["user_id"],
        repository_id=repository_id,
        ready_only=ready_only,
    )

    if repository is None:
        raise HTTPException(
            status_code=404,
            detail="Repository not found.",
        )

    return repository


def require_owned_repository(
    repository_id: str,
    user: dict = Depends(require_user),
    ownership_service: RepositoryOwnershipService = Depends(
        get_ownership_service
    ),
) -> dict:
    """
    Require an authenticated owner and a ready
    repository identified by a path parameter.
    """

    return authorize_repository(
        repository_id=repository_id,
        user=user,
        ownership_service=ownership_service,
        ready_only=True,
    )


def require_owned_repository_mutation(
    repository: dict = Depends(
        require_owned_repository
    ),
    _trusted_origin: None = Depends(
        require_trusted_origin
    ),
) -> dict:
    """
    Require repository ownership and a trusted
    origin before modifying a ready repository.
    """

    return repository
