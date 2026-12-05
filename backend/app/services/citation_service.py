import re


class CitationService:
    """
    Assigns evidence identifiers, formats source context,
    validates generated citations and returns cited sources.
    """

    CITATION_PATTERN = re.compile(r"\[E([1-9][0-9]*)\]")

    GROUPED_CITATION_PATTERN = re.compile(
        r"\[\s*(E[1-9][0-9]*(?:\s*,\s*E[1-9][0-9]*)+)\s*\]"
    )

    @classmethod
    def normalize_citations(cls, answer: str) -> str:
        def expand_group(match):
            identifiers = re.findall(
                r"E[1-9][0-9]*",
                match.group(1)
            )
            return " ".join(
                f"[{identifier}]"
                for identifier in identifiers
            )

        return cls.GROUPED_CITATION_PATTERN.sub(
            expand_group,
            answer
        )

    ABSTENTION = (
        "I couldn't find that information in the repository."
    )

    VALIDATION_FAILURE = (
        "I couldn't generate an answer with valid repository "
        "citations. Please try a more specific question."
    )

    @staticmethod
    def prepare_evidence(chunks: list) -> list[dict]:

        evidence = []
        seen = set()

        for chunk in chunks:

            content = chunk.get("content", "")
            path = chunk.get("file_path", "")

            if not content.strip() or not path:
                continue

            identity = (
                chunk.get("chunk_id")
                or (path, chunk.get("chunk_index"))
            )

            if identity in seen:
                continue

            seen.add(identity)

            item = dict(chunk)

            item["evidence_id"] = (
                f"E{len(evidence) + 1}"
            )

            start = item.get("start_line")
            end = item.get("end_line")

            valid_range = (
                type(start) is int
                and type(end) is int
                and start >= 1
                and end >= start
                and end - start + 1
                == len(content.split("\n"))
            )

            if not valid_range:

                item["start_line"] = None
                item["end_line"] = None

            evidence.append(item)

        return evidence

    @staticmethod
    def format_evidence(chunk: dict) -> str:

        evidence_id = chunk["evidence_id"]

        path = (
            chunk.get("relative_path")
            or chunk.get("file_path")
            or "Unknown"
        )

        content = chunk["content"]

        start = chunk.get("start_line")
        end = chunk.get("end_line")

        if start is not None and end is not None:

            numbered_content = "\n".join(
                f"{number}: {line}"
                for number, line in enumerate(
                    content.split("\n"),
                    start=start
                )
            )

            line_range = f"{start}-{end}"

        else:

            numbered_content = content

            line_range = "Unavailable (legacy index)"

        return (
            f"[{evidence_id}]\n"
            f"File: {chunk.get('file_name', 'Unknown')}\n"
            f"Path: {path}\n"
            f"Language: {chunk.get('language', '')}\n"
            f"Lines: {line_range}\n"
            f"Content:\n{numbered_content}"
        )

    def validate_answer(
        self,
        answer: str,
        evidence: list[dict]
    ) -> dict:

        answer = self.normalize_citations(
            answer.strip()
        )

        if answer == self.ABSTENTION:

            return {
                "answer": answer,
                "sources": [],
                "citation_status": "abstained"
            }

        evidence_map = {
            chunk["evidence_id"]: chunk
            for chunk in evidence
        }

        cited_ids = list(dict.fromkeys(
            f"E{number}"
            for number in self.CITATION_PATTERN.findall(
                answer
            )
        ))

        citation_like = re.findall(
            r"\[E[^\]\n]*\]",
            answer
        )

        malformed = any(
            self.CITATION_PATTERN.fullmatch(token) is None
            for token in citation_like
        )

        # Detect incomplete numeric citation markers as well as closed malformed markers.
        malformed = malformed or bool(re.search(r"\[E[0-9]+(?=\s|$)(?![^\n\]]*\])", answer))

        if (
            not answer
            or not cited_ids
            or malformed
            or any(
                evidence_id not in evidence_map
                for evidence_id in cited_ids
            )
        ):

            return {
                "answer": self.VALIDATION_FAILURE,
                "sources": [],
                "citation_status": "invalid"
            }

        sources = []

        for evidence_id in cited_ids:

            chunk = evidence_map[evidence_id]

            sources.append({
                "evidence_id": evidence_id,
                "chunk_id": chunk.get("chunk_id"),
                "file": chunk.get(
                    "file_name",
                    "Unknown"
                ),
                "path": chunk["file_path"],
                "relative_path": chunk.get(
                    "relative_path"
                ),
                "start_line": chunk.get("start_line"),
                "end_line": chunk.get("end_line"),
                "relevance": None
            })

        return {
            "answer": answer,
            "sources": sources,
            "citation_status": "valid"
        }