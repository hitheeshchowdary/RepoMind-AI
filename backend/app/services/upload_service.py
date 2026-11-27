import tempfile
import uuid
from pathlib import PurePosixPath
from pathlib import Path
import os
import shutil
import zipfile
import subprocess
import re
import stat
from fastapi import UploadFile
class UploadService:
    """
    Handles repository source operations:

    - Save uploaded ZIP file
    - Extract ZIP contents
    - Clone public GitHub repositories
    """

    def __init__(self):
        self.upload_dir = Path("uploads")
        self.upload_dir.mkdir(exist_ok=True)

        self.extracted_dir = self.upload_dir / "extracted"
        self.extracted_dir.mkdir(
            parents=True,
            exist_ok=True,
        )
    def save_and_extract(self, file: UploadFile):
        """
        Extract a ZIP into a fresh staging directory,
        validate its contents, and replace the previous
        extracted repository only after successful extraction.
        """

        MAX_ZIP_SIZE = 50 * 1024 * 1024
        MAX_EXTRACTED_SIZE = 250 * 1024 * 1024
        MAX_FILES = 10000

        filename = file.filename or ""

        # Validate uploaded filename
        if not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._ -]*\.zip",
            filename,
            re.IGNORECASE,
        ):
            raise ValueError("Invalid ZIP filename.")
        repository_name = Path(filename).stem
        destination = self.upload_dir / filename
        extract_folder = self.extracted_dir / repository_name
        # Unique temporary workspace
        staging_dir = Path(
            tempfile.mkdtemp(
                prefix=".staging-",
                dir=self.extracted_dir,
            )
        )

        temporary_zip = staging_dir / "upload.zip"
        staging_repo = staging_dir / "repository"
        staging_repo.mkdir()

        backup_folder = (
            self.extracted_dir
            / f".backup-{uuid.uuid4().hex}"
        )
        try:
            # Save upload with a size limit
            uploaded_size = 0
            with temporary_zip.open("wb") as buffer:
                while True:
                    chunk = file.file.read(1024 * 1024)

                    if not chunk:
                        break
                    uploaded_size += len(chunk)
                    if uploaded_size > MAX_ZIP_SIZE:
                        raise ValueError(
                            "ZIP exceeds the 50 MB upload limit."
                        )
                    buffer.write(chunk)
            # Validate archive before extraction
            with zipfile.ZipFile(temporary_zip, "r") as zip_ref:
                members = zip_ref.infolist()
                if not members:
                    raise ValueError("ZIP archive is empty.")

                if len(members) > MAX_FILES:
                    raise ValueError(
                        "ZIP contains too many entries."
                    )
                total_size = sum(
                    member.file_size for member in members
                )

                if total_size > MAX_EXTRACTED_SIZE:
                    raise ValueError(
                        "Extracted repository exceeds 250 MB."
                    )

                seen_paths = set()

                for member in members:

                    name = member.filename.replace("\\", "/")
                    member_path = PurePosixPath(name)

                    if (
                        member_path.is_absolute()
                        or ".." in member_path.parts
                        or not member_path.parts
                        or any(
                            ":" in part
                            or part.endswith((" ", "."))
                            or any(c in part for c in '<>"|?*')
                            for part in member_path.parts
                        )
                    ):
                        raise ValueError(
                            "Unsafe path detected in ZIP."
                        )

                    if any(
                        Path(part).is_reserved()
                        for part in member_path.parts
                    ):
                        raise ValueError(
                            "Reserved filename detected in ZIP."
                        )

                    normalized = member_path.as_posix().casefold()

                    if normalized in seen_paths:
                        raise ValueError(
                            "Duplicate archive path detected."
                        )

                    seen_paths.add(normalized)

                    mode = member.external_attr >> 16

                    if stat.S_ISLNK(mode):
                        raise ValueError(
                            "Symbolic links are not allowed."
                        )

                    target = staging_repo.joinpath(
                        *member_path.parts
                    ).resolve()

                    if not target.is_relative_to(
                        staging_repo.resolve()
                    ):
                        raise ValueError(
                            "Unsafe extraction destination."
                        )

                # Extract validated entries
                for member in members:

                    member_path = PurePosixPath(
                        member.filename.replace("\\", "/")
                    )

                    target = staging_repo.joinpath(
                        *member_path.parts
                    )

                    if member.is_dir():
                        target.mkdir(
                            parents=True,
                            exist_ok=True,
                        )
                    else:
                        target.parent.mkdir(
                            parents=True,
                            exist_ok=True,
                        )

                        with zip_ref.open(member) as source:
                            with target.open("xb") as output:
                                shutil.copyfileobj(source, output)

            # Normalize ZIP archives containing a single
            # top-level repository directory.
            entries = list(staging_repo.iterdir())

            if len(entries) == 1 and entries[0].is_dir():
                repository_root = entries[0]
            else:
                repository_root = staging_repo

            if not any(repository_root.rglob("*")):
                raise ValueError(
                    "Repository contains no extractable content."
                )

            # Preserve previous repository until the
            # new archive has been extracted successfully.
            if extract_folder.exists():
                extract_folder.rename(backup_folder)

            try:
                repository_root.rename(extract_folder)
            except Exception:
                if backup_folder.exists():
                    backup_folder.rename(extract_folder)
                raise

            # Store the uploaded archive
            os.replace(temporary_zip, destination)

            # Remove previous extracted copy
            if backup_folder.exists():
                shutil.rmtree(
                    backup_folder,
                    ignore_errors=True,
                )

            print(
                f"[UploadService] Clean extraction completed: "
                f"{repository_name}"
            )

            return destination, extract_folder

        except zipfile.BadZipFile as error:
            raise ValueError("Invalid ZIP archive.") from error

        finally:
            shutil.rmtree(
                staging_dir,
                ignore_errors=True,
            )


    def clone_github_repository(
        self,
        repository_url: str,
    ) -> Path:
        """
        Clones a public GitHub repository.

        Returns:
            Path: Cloned repository directory.
        """

        repository_url = repository_url.strip()

        pattern = (
            r"^https://github\.com/[\w.-]+/"
            r"[\w.-]+(?:\.git)?/?$"
        )

        if not re.match(pattern, repository_url):
            raise ValueError(
                "Please provide a valid public GitHub repository URL."
            )

        repository_name = (
            repository_url.rstrip("/")
            .split("/")[-1]
        )

        if repository_name.endswith(".git"):
            repository_name = repository_name[:-4]

        repository_path = (
            self.extracted_dir / repository_name
        )

        def remove_readonly(
            func,
            path,
            exc_info,
        ):
            try:
                os.chmod(
                    path,
                    stat.S_IWRITE,
                )
                func(path)
            except Exception:
                raise

        # Remove previous clone if it exists
        if repository_path.exists():
            try:
                shutil.rmtree(
                    repository_path,
                    onerror=remove_readonly,
                )
            except Exception as exc:
                raise RuntimeError(
                    "Unable to remove existing "
                    f"repository directory: {exc}"
                )

        # Clone repository
        try:
            subprocess.run(
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    repository_url,
                    str(repository_path),
                ],
                check=True,
                capture_output=True,
                text=True,
            )

        except FileNotFoundError:
            raise RuntimeError(
                "Git is not installed or is not "
                "available in the system PATH."
            )

        except subprocess.CalledProcessError as exc:
            error_message = (
                exc.stderr.strip()
                or "Git clone failed."
            )

            raise RuntimeError(error_message)

        # Git metadata is not required for analysis.
        git_directory = repository_path / ".git"

        if git_directory.exists():
            try:
                shutil.rmtree(
                    git_directory,
                    onerror=remove_readonly,
                )
            except Exception as exc:
                raise RuntimeError(
                    "Repository was cloned, but the "
                    f".git directory could not be removed: {exc}"
                )

        return repository_path