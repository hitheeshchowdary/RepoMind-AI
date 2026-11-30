
import json
import os
import tempfile

from pathlib import Path
from threading import RLock


class RepositoryMetadataService:
    """Persistent repository metadata with atomic writes."""

    _lock = RLock()

    def __init__(
        self,
        storage_path: str = "data/repositories.json",
    ):
        self.storage_path = Path(storage_path)

        with self._lock:
            self.storage_path.parent.mkdir(
                parents=True,
                exist_ok=True,
            )

            if not self.storage_path.exists():
                self._save_data({})

    def save_repository(
        self,
        repository_name: str,
        files: list,
    ):
        with self._lock:
            data = self._load_data()

            data[repository_name] = {
                "repository_name": repository_name,
                "files": files,
            }

            self._save_data(data)

    def get_all_repositories(self) -> list[dict]:

        with self._lock:
            data = self._load_data()

            return [
                repository
                for repository in data.values()
                if isinstance(repository, dict)
            ]

    def get_repository(
        self,
        repository_name: str,
    ) -> dict | None:

        with self._lock:
            data = self._load_data()
            return data.get(repository_name)

    def delete_repository(
        self,
        repository_name: str,
    ):
        with self._lock:
            data = self._load_data()

            if repository_name in data:
                del data[repository_name]
                self._save_data(data)

    def _load_data(self) -> dict:

        try:
            with self.storage_path.open(
                "r",
                encoding="utf-8",
            ) as file:

                data = json.load(file)

        except FileNotFoundError:
            return {}

        except json.JSONDecodeError as error:
            raise RuntimeError(
                "Repository metadata is corrupted."
            ) from error

        if not isinstance(data, dict):
            raise RuntimeError(
                "Invalid repository metadata format."
            )

        return data

    def _save_data(self, data: dict):

        temporary_path = None

        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.storage_path.parent,
                prefix=".repositories-",
                suffix=".tmp",
                delete=False,
            ) as file:

                temporary_path = Path(file.name)

                json.dump(
                    data,
                    file,
                    indent=4,
                )

                file.flush()
                os.fsync(file.fileno())

            os.replace(
                temporary_path,
                self.storage_path,
            )

        finally:
            if temporary_path is not None:
                temporary_path.unlink(
                    missing_ok=True
                )
