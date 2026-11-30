
"""Coordinate concurrent repository operations."""

import hashlib
import inspect

from collections.abc import Mapping
from contextlib import contextmanager
from functools import wraps
from threading import RLock


class RepositoryLifecycleService:
    """
    Bounded repository lock management.

    Uses striped locks to prevent unbounded
    lock allocation in a single backend process.
    """

    LOCK_COUNT = 256

    _locks = tuple(
        RLock() for _ in range(256)
    )

    @classmethod
    def _get_lock(cls, repository_id: str):

        if (
            not isinstance(repository_id, str)
            or not repository_id
        ):
            raise ValueError(
                "Invalid repository identity."
            )

        digest = hashlib.sha256(
            repository_id.encode("utf-8")
        ).digest()

        index = (
            int.from_bytes(digest[:8], "big")
            % cls.LOCK_COUNT
        )

        return cls._locks[index]

    @classmethod
    @contextmanager
    def operation(cls, repository_id: str):

        lock = cls._get_lock(repository_id)

        with lock:
            yield


def serialize_repository(
    parameter: str,
    field: str | None = None,
):
    """
    Serialize synchronous functions using the
    repository identity from an existing argument.

    Preserves the function signature for FastAPI
    dependency injection.
    """

    def decorate(function):

        if inspect.iscoroutinefunction(function):
            raise TypeError(
                "Repository serialization requires "
                "a synchronous function."
            )

        signature = inspect.signature(function)

        if parameter not in signature.parameters:
            raise ValueError(
                "Repository parameter not found."
            )

        @wraps(function)
        def wrapped(*args, **kwargs):

            bound = signature.bind(
                *args,
                **kwargs,
            )

            bound.apply_defaults()

            repository_id = bound.arguments[
                parameter
            ]

            if field is not None:

                if isinstance(
                    repository_id,
                    Mapping,
                ):
                    repository_id = repository_id[
                        field
                    ]

                else:
                    repository_id = getattr(
                        repository_id,
                        field,
                    )

            with RepositoryLifecycleService.operation(
                repository_id
            ):
                return function(*args, **kwargs)

        return wrapped

    return decorate
