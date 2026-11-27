
import re


class CodeTokenizer:
    """
    Code-aware tokenizer for lexical repository retrieval.

    Supports:
    - Natural language
    - snake_case identifiers
    - camelCase identifiers
    - PascalCase identifiers
    - Acronyms
    - File names and paths
    """

    IDENTIFIER_PATTERN = re.compile(
        r"[A-Za-z0-9_]+"
    )

    CAMEL_CASE_PATTERN = re.compile(
        r"([a-z0-9])([A-Z])"
    )

    ACRONYM_PATTERN = re.compile(
        r"([A-Z]+)([A-Z][a-z])"
    )

    STOP_WORDS = frozenset({
        "a", "an", "the", "is", "are",
        "was", "were", "be", "been",
        "of", "to", "in", "on", "at",
        "for", "from", "by", "with",
        "and", "or", "it", "its",
        "this", "that", "these", "those",
        "what", "which", "who", "when",
        "where", "why", "how",
        "does", "do", "did",
        "can", "could", "would", "should",
        "please", "me", "you", "your",
        "tell", "show", "explain",
        "about"
    })

    @classmethod
    def split_identifier(
        cls,
        identifier: str
    ) -> list[str]:

        if not identifier:
            return []

        normalized = identifier.replace("_", " ")

        normalized = cls.ACRONYM_PATTERN.sub(
            r"\1 \2",
            normalized
        )

        normalized = cls.CAMEL_CASE_PATTERN.sub(
            r"\1 \2",
            normalized
        )

        return [
            part.lower()
            for part in normalized.split()
            if part
        ]

    @classmethod
    def tokenize(
        cls,
        text: str,
        remove_stop_words: bool = False,
        unique: bool = False
    ) -> list[str]:

        if not text or not text.strip():
            return []

        tokens = []

        for identifier in cls.IDENTIFIER_PATTERN.findall(
            text
        ):
            candidates = [
                identifier.lower(),
                *cls.split_identifier(identifier)
            ]

            # Avoid duplicating a token simply because
            # the original identifier and its split
            # representation are identical.
            candidates = list(
                dict.fromkeys(candidates)
            )

            for token in candidates:

                if not token.strip("_"):
                    continue

                if (
                    remove_stop_words
                    and token in cls.STOP_WORDS
                ):
                    continue

                tokens.append(token)

        if unique:
            tokens = list(dict.fromkeys(tokens))

        return tokens

    @classmethod
    def normalize_document(
        cls,
        text: str
    ) -> str:

        return " ".join(
            cls.tokenize(
                text,
                remove_stop_words=False,
                unique=False
            )
        )

    @classmethod
    def query_tokens(
        cls,
        question: str
    ) -> list[str]:

        return cls.tokenize(
            question,
            remove_stop_words=True,
            unique=True
        )

    @classmethod
    def build_fts_query(
        cls,
        question: str,
        max_terms: int = 32
    ) -> str:

        if max_terms < 1:
            raise ValueError(
                "max_terms must be positive."
            )

        tokens = cls.query_tokens(
            question
        )[:max_terms]

        # Quote each token so user input cannot
        # directly introduce FTS query operators.
        return " OR ".join(
            '"' + token.replace('"', '""') + '"'
            for token in tokens
        )
