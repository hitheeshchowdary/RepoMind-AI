
import re
import sqlite3

from pathlib import Path

from app.services.lexical_search_service import (
    LexicalSearchService
)


class ExactSearchService:
    """
    Exact filename and symbol-definition retrieval.

    Uses the existing lexical database without
    regenerating embeddings or executing source code.
    """

    FILE_PATTERN = re.compile(
        r"[\w.-]+\."
        r"(?:jsx|tsx|json|yaml|html|scss|"
        r"java|cpp|css|xml|sql|py|js|ts|"
        r"md|yml|txt|go|rs|rb|php|cs|c|h)"
        r"\b",
        re.IGNORECASE
    )

    SYMBOL_PATTERN = re.compile(
        r"\b[A-Za-z_][A-Za-z0-9_]*\b"
    )

    def __init__(self, database_path=None):

        self.database_path = Path(
            database_path
            or LexicalSearchService.DEFAULT_DATABASE
        )

    @classmethod
    def extract_targets(cls, question: str):

        filenames = list(dict.fromkeys(
            match.lower()
            for match in cls.FILE_PATTERN.findall(
                question
            )
        ))

        remaining = cls.FILE_PATTERN.sub(
            " ",
            question
        )

        symbols = []

        for token in cls.SYMBOL_PATTERN.findall(
            remaining
        ):

            is_snake_case = "_" in token

            is_camel_case = bool(
                re.search(r"[a-z][A-Z]", token)
            )

            if is_snake_case or is_camel_case:
                symbols.append(token)

        # Support explicitly quoted identifiers.
        quoted_symbols = re.findall(
            r"`([A-Za-z_][A-Za-z0-9_]*)`",
            remaining
        )

        symbols.extend(quoted_symbols)

        return {
            "filenames": filenames[:8],
            "symbols": list(
                dict.fromkeys(symbols)
            )[:16]
        }

    @staticmethod
    def definition_matches(
        content: str,
        symbol: str
    ) -> bool:

        escaped = re.escape(symbol)

        patterns = [
            # Python definitions and named
            # JavaScript/TypeScript functions.
            rf"^\s*(?:async\s+)?"
            rf"def\s+{escaped}\s*\(",

            rf"^\s*(?:export\s+)?"
            rf"(?:default\s+)?"
            rf"class\s+{escaped}\b",

            rf"^\s*(?:export\s+)?"
            rf"(?:default\s+)?"
            rf"(?:async\s+)?"
            rf"function\s+{escaped}\s*\(",

            # JavaScript arrow function declarations.
            rf"^\s*(?:export\s+)?"
            rf"(?:const|let|var)\s+"
            rf"{escaped}\s*=\s*"
            rf"(?:async\s+)?"
            rf"(?:\([^)]*\)|\w+)\s*=>"
        ]

        return any(
            re.search(
                pattern,
                content,
                re.MULTILINE
            )
            for pattern in patterns
        )

    @staticmethod
    def reference_matches(
        content: str,
        symbol: str
    ) -> bool:

        return bool(
            re.search(
                rf"\b{re.escape(symbol)}\b",
                content
            )
        )

    def search(
        self,
        repository_name: str,
        query: str,
        top_k: int = 10,
        file_name: str | None = None
    ) -> list[dict]:

        if not repository_name.strip():
            raise ValueError(
                "Repository name cannot be empty."
            )

        if not 1 <= top_k <= 100:
            raise ValueError(
                "top_k must be between 1 and 100."
            )

        targets = self.extract_targets(query)

        filenames = targets["filenames"]
        symbols = targets["symbols"]

        if file_name:
            filenames = [file_name.lower()]

        if not filenames and not symbols:
            return []

        if not self.database_path.is_file():
            return []

        sql = """
            SELECT *
            FROM lexical_chunks
            WHERE repository_name = ?
        """

        parameters = [repository_name]

        if filenames:

            placeholders = ",".join(
                "?" for _ in filenames
            )

            sql += (
                " AND LOWER(file_name) IN "
                f"({placeholders})"
            )

            parameters.extend(filenames)

        database_uri = (
            self.database_path.resolve().as_uri()
            + "?mode=ro"
        )

        connection = sqlite3.connect(
            database_uri,
            uri=True,
            timeout=10
        )

        connection.row_factory = sqlite3.Row

        try:
            rows = connection.execute(
                sql,
                parameters
            ).fetchall()

        finally:
            connection.close()

        results = []

        for row in rows:

            chunk = dict(row)

            content = chunk["content"]

            matched_definitions = []
            matched_references = []

            filename_match = (
                chunk["file_name"].lower()
                in filenames
            )

            for symbol in symbols:

                if self.definition_matches(
                    content,
                    symbol
                ):
                    matched_definitions.append(
                        symbol
                    )

                elif self.reference_matches(
                    content,
                    symbol
                ):
                    matched_references.append(
                        symbol
                    )

            if not (
                filename_match
                or matched_definitions
                or matched_references
            ):
                continue

            score = (
                100 * int(filename_match)
                + 50 * len(matched_definitions)
                + 5 * len(matched_references)
            )

            chunk["exact_score"] = score

            chunk["matched_definitions"] = (
                matched_definitions
            )

            chunk["matched_references"] = (
                matched_references
            )

            chunk["filename_match"] = (
                filename_match
            )

            chunk["retrieval_method"] = "exact"

            results.append(chunk)

        results.sort(
            key=lambda chunk: (
                -chunk["exact_score"],
                chunk["file_path"],
                chunk["chunk_index"]
            )
        )

        results = results[:top_k]

        for rank, chunk in enumerate(
            results,
            start=1
        ):
            chunk["exact_rank"] = rank

        return results
