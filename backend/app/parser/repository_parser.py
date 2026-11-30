
from pathlib import Path
import os

from app.parser.python_parser import parse_python_source

from app.services.file_reader_service import (
    FileReaderService,
)

from app.services.chunk_service import (
    ChunkService,
)

from app.services.file_security_service import (
    FileSecurityService,
)


# =========================================================
# SUPPORTED FILE TYPES
# =========================================================

SUPPORTED_EXTENSIONS = {
    ".py": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript React",
    ".ts": "TypeScript",
    ".tsx": "TypeScript React",
    ".java": "Java",
    ".cpp": "C++",
    ".c": "C",
    ".h": "C/C++ Header",
    ".hpp": "C/C++ Header",
    ".cs": "C#",
    ".go": "Go",
    ".rs": "Rust",
    ".php": "PHP",
    ".rb": "Ruby",
    ".html": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".md": "Markdown",
    ".json": "JSON",
    ".xml": "XML",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".sql": "SQL",
}


# =========================================================
# FILE SIZE LIMIT
# =========================================================

MAX_FILE_SIZE_BYTES = (
    FileReaderService.MAX_FILE_SIZE_BYTES
)


# =========================================================
# REPOSITORY PARSER
# =========================================================

def parse_repository(repository_path: str):
    """
    Safely parse supported repository source files.

    Responsibilities:

    - Apply centralized file security exclusions.
    - Reject unsafe filesystem paths.
    - Enforce individual file size limits.
    - Read source using bounded file operations.
    - Preserve repository-relative paths.
    - Generate chunks with citation metadata.
    - Extract Python AST information without
      reopening or executing source files.
    """

    repository_root = Path(repository_path)

    if (
        not FileSecurityService.is_safe_path(
            repository_root,
            repository_root,
        )
        or not repository_root.is_dir()
    ):
        raise ValueError(
            "Repository directory is unavailable or unsafe."
        )

    files = []

    file_reader = FileReaderService()
    chunk_service = ChunkService()

    skipped_directories = 0
    skipped_files = 0
    skipped_large_files = 0

    print("\n" + "=" * 60)
    print("SCANNING REPOSITORY")
    print("=" * 60 + "\n")

    for root, dirs, filenames in os.walk(
        repository_root,
        topdown=True,
        followlinks=False,
    ):

        current_path = Path(root)

        # -------------------------------------------------
        # Validate directories before traversal
        # -------------------------------------------------

        allowed_directories = []

        for directory in sorted(dirs):

            directory_path = (
                current_path / directory
            )

            relative_directory = (
                directory_path.relative_to(
                    repository_root
                ).as_posix()
            )

            if (
                FileSecurityService
                .should_ignore_directory_path(
                    relative_directory
                )
            ):
                skipped_directories += 1
                continue

            if not FileSecurityService.is_safe_path(
                repository_root,
                directory_path,
            ):
                skipped_directories += 1
                continue

            allowed_directories.append(directory)

        dirs[:] = allowed_directories

        # -------------------------------------------------
        # Process eligible repository files
        # -------------------------------------------------

        for filename in sorted(filenames):

            file_path = current_path / filename

            relative_path = file_path.relative_to(
                repository_root
            ).as_posix()

            # Centralized sensitive-file exclusion.
            if FileSecurityService.should_ignore_path(
                relative_path
            ):
                skipped_files += 1
                continue

            extension = file_path.suffix.lower()

            if extension not in SUPPORTED_EXTENSIONS:
                continue

            # Reject symbolic links, junctions and
            # unsafe filesystem paths.
            if not FileSecurityService.is_safe_path(
                repository_root,
                file_path,
            ):
                skipped_files += 1
                continue

            try:

                if not file_path.is_file():
                    skipped_files += 1
                    continue

                file_size = file_path.stat().st_size

            except OSError:

                skipped_files += 1
                continue

            # -------------------------------------------------
            # Validate individual file size
            # -------------------------------------------------

            if file_size > MAX_FILE_SIZE_BYTES:

                skipped_large_files += 1
                continue

            # -------------------------------------------------
            # Bounded source reading
            # -------------------------------------------------

            success, content = file_reader.read_file(
                file_path
            )

            if not success:

                skipped_files += 1
                continue

            # -------------------------------------------------
            # Build file metadata
            # -------------------------------------------------

            language = SUPPORTED_EXTENSIONS[
                extension
            ]

            file_info = {
                "name": file_path.name,
                "path": file_path.as_posix(),
                "relative_path": relative_path,
                "extension": extension,
                "language": language,
                "size_kb": round(
                    file_size / 1024,
                    2,
                ),
                "content": content,
            }

            # -------------------------------------------------
            # Generate chunks with citation metadata
            # -------------------------------------------------

            file_info["chunks"] = (
                chunk_service.chunk_text(
                    repository_name=repository_root.name,
                    file_name=file_path.name,
                    file_path=file_path.as_posix(),
                    language=language,
                    text=content,
                    relative_path=relative_path,
                )
            )

            # -------------------------------------------------
            # Python AST parsing using existing content
            # -------------------------------------------------

            if extension == ".py":

                try:

                    file_info.update(
                        parse_python_source(content)
                    )

                except (
                    SyntaxError,
                    ValueError,
                    RecursionError,
                ):

                    # Preserve source chunks so invalid
                    # Python files remain available for
                    # repository analysis.
                    file_info.update({
                        "functions": [],
                        "classes": [],
                        "imports": [],
                    })

            files.append(file_info)

    # =====================================================
    # FINAL SUMMARY
    # =====================================================

    print("\n" + "=" * 60)
    print("REPOSITORY SCAN COMPLETED")
    print("=" * 60)

    print(
        f"Total files analyzed: {len(files)}"
    )

    print(
        f"Directories skipped: {skipped_directories}"
    )

    print(
        f"Files skipped: {skipped_files}"
    )

    print(
        f"Large files skipped: {skipped_large_files}"
    )

    print("=" * 60 + "\n")

    return files
