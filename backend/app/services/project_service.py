from collections import Counter
from pathlib import PurePath

from app.services.repository_metadata_service import (
    RepositoryMetadataService,
)

from app.services.lexical_search_service import (
    LexicalSearchService,
)

from app.services.issue_storage_service import (
    IssueStorageService,
)



class ProjectService:
    """
    Handles repository-level analysis such as:

    - Project structure
    - Project overview
    - Technology detection
    """

    def build_structure(
        self,
        files: list,
    ) -> str:
        """
        Build a clean repository file structure.
        """

        if not files:
            return "No files were found."

        paths = []

        for file in files:

            file_path = (
                file.get("path")
                or file.get("file_path")
                or ""
            )

            if file_path:
                paths.append(
                    file_path.replace(
                        "\\",
                        "/",
                    )
                )

        if not paths:
            return "No file paths were found."

        common_prefix = self._find_common_prefix(
            paths
        )

        relative_paths = []

        for path in paths:

            relative_path = path

            if common_prefix and path.startswith(
                common_prefix
            ):
                relative_path = path[
                    len(common_prefix):
                ].lstrip("/")

            relative_paths.append(
                relative_path
            )

        tree = {}

        for path in relative_paths:

            parts = [
                part
                for part in path.split("/")
                if part
            ]

            current = tree

            for part in parts:
                current = current.setdefault(
                    part,
                    {},
                )

        return self._format_tree(tree)

    def _find_common_prefix(
        self,
        paths: list[str],
    ) -> str:
        """
        Find the common parent directory of
        repository file paths.
        """

        if not paths:
            return ""

        split_paths = [
            path.split("/")
            for path in paths
        ]

        common_parts = []

        for parts in zip(*split_paths):

            if len(set(parts)) == 1:
                common_parts.append(parts[0])
            else:
                break

        if not common_parts:
            return ""

        return "/".join(
            common_parts
        )

    def _format_tree(
        self,
        tree: dict,
        prefix: str = "",
    ) -> str:
        """
        Convert a nested dictionary into a
        readable tree structure.
        """

        lines = []

        items = sorted(
            tree.items(),
            key=lambda item: (
                bool(item[1]),
                item[0].lower(),
            ),
        )

        for index, (name, children) in enumerate(
            items
        ):

            is_last = (
                index == len(items) - 1
            )

            connector = (
                "└── "
                if is_last
                else "├── "
            )

            lines.append(
                f"{prefix}{connector}{name}"
            )

            if children:

                extension = (
                    "    "
                    if is_last
                    else "│   "
                )

                lines.extend(
                    self._format_tree(
                        children,
                        prefix + extension,
                    ).splitlines()
                )

        return "\n".join(lines)

    def get_repository_summary(
        self,
        files: list,
    ) -> str:
        """
        Generate factual metadata about the repository.
        """

        if not files:
            return (
                "No repository files were found."
            )

        language_counter = Counter()
        extension_counter = Counter()

        for file in files:

            language = file.get(
                "language"
            )

            extension = file.get(
                "extension"
            )

            if language:
                language_counter[
                    language
                ] += 1

            if extension:
                extension_counter[
                    extension
                ] += 1

        lines = [
            f"Total files analyzed: {len(files)}"
        ]

        if language_counter:

            languages = ", ".join(
                f"{language} ({count})"
                for language, count
                in language_counter.most_common()
            )

            lines.append(
                f"Languages detected: {languages}"
            )

        if extension_counter:

            extensions = ", ".join(
                f"{extension} ({count})"
                for extension, count
                in extension_counter.most_common()
            )

            lines.append(
                f"File types: {extensions}"
            )

        return "\n".join(lines)

    def is_structure_question(
        self,
        question: str,
    ) -> bool:
        """
        Backward-compatible helper.
        """

        keywords = [
            "structure",
            "folder structure",
            "file structure",
            "repository structure",
            "project structure",
        ]

        normalized_question = (
            question.lower()
            .strip()
        )

        return any(
            keyword in normalized_question
            for keyword in keywords
        )
    def get_projects(self) -> list[dict]:
        """
        Return all previously indexed repositories.
        """

        metadata_service = RepositoryMetadataService()

        return metadata_service.get_all_repositories()

    def get_project(
        self,
        repository_name: str,
    ) -> dict | None:
        """
        Retrieve one repository's metadata.
        """

        metadata_service = RepositoryMetadataService()

        return metadata_service.get_repository(
            repository_name
        )

    def delete_project(
        self,
        repository_name: str,
    ) -> bool:
        """
        Remove one repository from indexed project history.

        Delete only repository-specific embeddings,
        lexical entries, code findings and metadata.
        """

        if (
            not repository_name
            or not repository_name.strip()
            or len(repository_name) > 200
            or repository_name in {".", ".."}
            or any(
                character in repository_name
                for character in ("/", "\\", ":", "\x00")
            )
        ):
            raise ValueError("Invalid repository name.")

        metadata_service = RepositoryMetadataService()

        repository = metadata_service.get_repository(
            repository_name
        )

        if repository is None:
            return False

        # Import locally to avoid unnecessary initialization
        # when using repository structure and summary methods.
        from app.vectorstore.chroma_service import (
            ChromaService,
        )

        chroma_service = ChromaService()
        lexical_service = LexicalSearchService()
        issue_storage = IssueStorageService()

        # Remove repository-specific dense embeddings.
        chroma_service.delete_repository_chunks(
            repository_name
        )

        # Remove repository-specific lexical entries.
        lexical_service.delete_repository(
            repository_name
        )

        # Remove stored code analysis findings.
        issue_storage.delete_scan(
            repository_name
        )

        # Remove metadata last, allowing cleanup to be
        # retried if an earlier storage operation fails.
        metadata_service.delete_repository(
            repository_name
        )

        return True
