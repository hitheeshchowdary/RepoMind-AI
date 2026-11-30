
import ast
from pathlib import Path

from app.services.file_reader_service import FileReaderService


def parse_python_source(source_code: str) -> dict:
    """
    Extract Python structure from previously read source.

    This function does not execute code or reopen files.
    """

    tree = ast.parse(source_code)

    functions = []
    classes = []
    imports = []

    for node in ast.walk(tree):

        if isinstance(node, ast.FunctionDef):
            functions.append(node.name)

        elif isinstance(node, ast.AsyncFunctionDef):
            functions.append(node.name)

        elif isinstance(node, ast.ClassDef):
            classes.append(node.name)

        elif isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)

        elif isinstance(node, ast.ImportFrom):

            module = node.module or ""

            for alias in node.names:
                imports.append(
                    f"{module}.{alias.name}"
                )

    return {
        "functions": functions,
        "classes": classes,
        "imports": imports,
    }


def parse_python_file(file_path: Path) -> dict:
    """
    Backward-compatible entry point for existing callers.

    Uses bounded file reading instead of unrestricted
    filesystem reads.
    """

    file_reader = FileReaderService()

    success, source_code = file_reader.read_file(
        file_path
    )

    if not success:
        raise ValueError(
            "Unable to read Python source file."
        )

    return parse_python_source(source_code)
