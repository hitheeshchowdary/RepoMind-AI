
from pathlib import Path
import stat


class FileSecurityService:
    """
    Centralized repository file exclusion and
    filesystem safety policy.

    Does not execute repository code.
    """

    IGNORED_DIRECTORIES = frozenset({
        # Version control
        ".git",
        ".svn",
        ".hg",

        # Dependencies and virtual environments
        "node_modules",
        ".venv",
        "venv",
        "env",
        "site-packages",

        # Development tools
        ".sf",
        ".sfdx",
        ".idea",
        ".vscode",
        ".github/modernize",

        # Sensitive configuration
        ".ssh",
        ".aws",
        ".azure",
        ".kube",
        ".gnupg",
        ".docker",
        ".config",
        "secrets",

        # Generated files
        "__pycache__",
        "dist",
        "build",
        "out",
        "target",
        ".next",
        ".nuxt",
        ".cache",
        "coverage",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".npm",
        ".yarn",
    })

    IGNORED_FILES = frozenset({
        ".ds_store",
        "thumbs.db",
        ".netrc",
        "_netrc",
        ".npmrc",
        ".pypirc",
        ".git-credentials",
        "credentials",
        "credentials.json",
        "credentials.yaml",
        "credentials.yml",
        "secrets.json",
        "secrets.yaml",
        "secrets.yml",
        "service-account.json",
        "service_account.json",
        "token.json",
        "tokens.json",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
        "npm-debug.log",
        "yarn-debug.log",
        "yarn-error.log",
    })

    SENSITIVE_EXTENSIONS = frozenset({
        ".pem",
        ".key",
        ".p12",
        ".pfx",
        ".jks",
        ".keystore",
        ".kdbx",
        ".ppk",
        ".sqlite",
        ".sqlite3",
        ".db",
    })

    @classmethod
    def should_ignore_directory(
        cls,
        directory_name: str,
    ) -> bool:

        name = directory_name.casefold()

        return name in cls.IGNORED_DIRECTORIES

    @classmethod
    def should_ignore_file(
        cls,
        filename: str,
    ) -> bool:

        name = filename.casefold()

        if name in cls.IGNORED_FILES:
            return True

        if name == ".env" or name.startswith(".env."):
            return True

        if name.endswith(".env"):
            return True

        if Path(name).suffix in cls.SENSITIVE_EXTENSIONS:
            return True

        if name.startswith(
            ("client_secret", "service-account-")
        ):
            return True

        return False

    @classmethod
    def should_ignore_path(
        cls,
        relative_path: str,
    ) -> bool:

        normalized = relative_path.replace("\\", "/")
        parts = normalized.casefold().split("/")

        if (
            not normalized
            or normalized.startswith("/")
            or any(
                part in {"", ".", ".."}
                for part in parts
            )
            or ":" in normalized
            or "\x00" in normalized
        ):
            return True

        for directory in parts[:-1]:

            if cls.should_ignore_directory(directory):
                return True

        for index in range(len(parts) - 2):

            pair = "/".join(
                parts[index:index + 2]
            )

            if pair in cls.IGNORED_DIRECTORIES:
                return True

        return cls.should_ignore_file(parts[-1])

    @classmethod
    def should_ignore_directory_path(
        cls,
        relative_path: str,
    ) -> bool:

        normalized = relative_path.replace("\\", "/")
        parts = normalized.casefold().split("/")

        if (
            not normalized
            or normalized.startswith("/")
            or ":" in normalized
            or "\x00" in normalized
            or any(
                part in {"", ".", ".."}
                for part in parts
            )
        ):
            return True

        if any(
            part in cls.IGNORED_DIRECTORIES
            for part in parts
        ):
            return True

        return any(
            "/".join(parts[index:index + 2])
            in cls.IGNORED_DIRECTORIES
            for index in range(len(parts) - 1)
        )


    @staticmethod
    def is_safe_path(
        repository_root: Path,
        candidate: Path,
    ) -> bool:
        """
        Reject paths outside the repository,
        symbolic links and Windows reparse points.

        This is a filesystem validation check,
        not an operating-system sandbox.
        """

        try:
            root = Path(repository_root).absolute()
            path = Path(candidate).absolute()

            relative = path.relative_to(root)

            current = root

            for part in (None, *relative.parts):

                if part is not None:
                    current = current / part

                if current.is_symlink():
                    return False

                if (
                    hasattr(current, "is_junction")
                    and current.is_junction()
                ):
                    return False

                attributes = getattr(
                    current.lstat(),
                    "st_file_attributes",
                    0,
                )

                reparse_flag = getattr(
                    stat,
                    "FILE_ATTRIBUTE_REPARSE_POINT",
                    0x400,
                )

                if attributes & reparse_flag:
                    return False

            resolved_root = root.resolve(strict=True)
            resolved_path = path.resolve(strict=True)

            return resolved_path.is_relative_to(
                resolved_root
            )

        except (OSError, ValueError, RuntimeError):
            return False
