from app.services.evidence_quality_service import EvidenceQualityService
import re
from app.services.local_reranker import LocalReranker
from app.services.adaptive_evidence import AdaptiveEvidence
from app.services.hierarchical_evidence import HierarchicalEvidence

from pathlib import PurePosixPath

from app.services.code_tokenizer import CodeTokenizer
from app.services.architecture_role_service import (
    ArchitectureRoleService
)
from app.services.exact_search_service import ExactSearchService


class EvidenceSelectionService:

    CODE_EXTENSIONS = {
        ".py", ".js", ".jsx", ".ts", ".tsx",
        ".java", ".cpp", ".c", ".cs", ".go",
        ".rs", ".php", ".rb", ".sql", ".h",
        ".hpp"
    }

    LOCK_FILES = {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "pipfile.lock",
        "cargo.lock"
    }

    def __init__(self):

        self.tokenizer = CodeTokenizer()

    def _tokens(self, text):

        return set(
            self.tokenizer.query_tokens(text)
        )

    def _overlap(self, query_tokens, text):

        if not query_tokens:
            return 0.0

        tokens = self._tokens(text)

        return (
            len(query_tokens & tokens)
            / len(query_tokens)
        )

    def _file_properties(self, chunk):

        path = chunk["file_path"].replace("\\", "/")

        filename = PurePosixPath(path).name.lower()

        extension = PurePosixPath(filename).suffix

        parts = path.lower().split("/")

        is_test = (
            filename == "test.py"
            or filename.startswith("test_")
            or filename.endswith("_test.py")
            or ".test." in filename
            or ".spec." in filename
            or "tests" in parts
            or "__tests__" in parts
        )

        is_evaluation = (
            "evaluation" in parts
            or filename.startswith("run_evaluation")
        )

        return {
            "filename": filename,
            "extension": extension,
            "is_code": extension in self.CODE_EXTENSIONS,
            "is_test": is_test,
            "is_evaluation": is_evaluation,
            "is_lock": filename in self.LOCK_FILES
        }

    def select(
        self,
        question: str,
        candidates: list[dict],
        expanded_queries: list[str] | None = None,
        top_k: int = 10
    ) -> list[dict]:

        if not question.strip() or not candidates:
            return []

        if not 1 <= top_k <= 100:
            raise ValueError(
                "top_k must be between 1 and 100."
            )

        question_tokens = self._tokens(question)

        query_token_sets = [
            self._tokens(query)
            for query in (expanded_queries or [question])
        ]

        targets = ExactSearchService.extract_targets(
            question
        )

        filenames = set(targets["filenames"])

        symbols = set(targets["symbols"])

        normalized = question.lower()
        topic = EvidenceQualityService.topic(question)

        wants_tests = bool(re.search(
            r"\b(test\w*|testing|unit tests)\b",
            normalized
        ))

        wants_evaluation = bool(re.search(
            r"\b(evaluation|benchmark\w*|metrics)\b",
            normalized
        ))

        wants_style = bool(re.search(
            r"\b(css|style\w*|styling|layout|design)\b",
            normalized
        ))

        wants_dependencies = bool(re.search(
            r"\b(dependenc\w*|packages|versions)\b",
            normalized
        ))

        broad_question = bool(re.search(
            r"\b(architectur\w*|workflow|pipeline|"
            r"overview|purpose|upload\w*|index\w*|"
            r"agentic|components)\b",
            normalized
        ))

        max_rrf = max(
            float(chunk.get("rrf_score", 0))
            for chunk in candidates
        ) or 1.0

        scored = []

        seen = set()

        for chunk in candidates:

            chunk_id = chunk["chunk_id"]

            if chunk_id in seen:
                continue

            seen.add(chunk_id)

            properties = self._file_properties(chunk)

            filename = properties["filename"]

            content = chunk["content"]
            explicitly_requested = filename in filenames
            if EvidenceQualityService.artifact(chunk) and not (explicitly_requested or wants_evaluation):
                continue
            if EvidenceQualityService.echo(question, chunk) and not explicitly_requested and not symbols:
                if not EvidenceQualityService.implementation_score(topic, chunk):
                    continue

            original_relevance = self._overlap(
                question_tokens,
                content
            )

            expanded_relevance = max(
                (
                    self._overlap(tokens, content)
                    for tokens in query_token_sets
                ),
                default=0.0
            )

            filename_relevance = max(
                (
                    self._overlap(tokens, filename)
                    for tokens in query_token_sets
                ),
                default=0.0
            )

            rrf = (
                float(chunk.get("rrf_score", 0))
                / max_rrf
            )

            score = (
                0.45 * rrf
                + 0.20 * original_relevance
                + 0.25 * expanded_relevance
                + 0.10 * filename_relevance
            )

            score += EvidenceQualityService.implementation_score(topic, chunk)
            if HierarchicalEvidence.enabled() and not filenames and not symbols:
                score += .20 * float(chunk.get("file_discovery_score", 0))
                score += .25 * float(chunk.get("file_chunk_score", 0))

            # Exact filename and definition priority.

            if filename in filenames:
                score += 1.0

            definitions = set(
                chunk.get("matched_definitions", [])
            )

            if definitions & symbols:
                score += 1.0

            # Prefer implementation for broad questions.

            if broad_question and properties["is_code"]:
                score += 0.12

            # Conditional noise penalties.

            explicitly_requested = filename in filenames

            if not explicitly_requested:

                if properties["is_test"] and not wants_tests:
                    score -= 0.22

                if (
                    properties["is_evaluation"]
                    and not wants_evaluation
                ):
                    score -= 0.22

                if (
                    properties["is_lock"]
                    and not wants_dependencies
                ):
                    score -= 0.40

                if (
                    properties["extension"] in {
                        ".css", ".scss"
                    }
                    and not wants_style
                ):
                    score -= 0.30

                if (
                    filename.startswith("readme")
                    and broad_question
                ):
                    score -= 0.08

            scored.append({
                **chunk,
                "selection_score": score,
                "original_relevance": original_relevance,
                "expanded_relevance": expanded_relevance
            })

        scored.sort(
            key=lambda chunk: (
                -chunk["selection_score"],
                chunk["file_path"],
                chunk["chunk_index"]
            )
        )

        # Preserve exact file/symbol priority. Learned ranking is opt-in.
        if not filenames and not symbols and top_k <= LocalReranker.MAX_CANDIDATES:
            if AdaptiveEvidence.enabled() and LocalReranker.enabled():
                scored = AdaptiveEvidence.pool(scored, LocalReranker.MAX_CANDIDATES)
            scored = LocalReranker.rerank(question, scored)

        # Specific symbol and file questions need
        # concentrated evidence, not forced diversity.

        if filenames or symbols:

            selected = scored[:top_k]

        elif AdaptiveEvidence.enabled():
            selected = AdaptiveEvidence.select(
                question, scored, top_k, wants_tests, wants_evaluation,
                wants_style, wants_dependencies
            )

        elif topic:
            selected = []
            counts = {}
            remaining = list(scored)
            while remaining and len(selected) < top_k:
                best = max(remaining, key=lambda c: c["selection_score"] - 0.18 * counts.get(c["file_path"], 0))
                selected.append(best)
                remaining.remove(best)
                counts[best["file_path"]] = counts.get(best["file_path"], 0) + 1

        elif ArchitectureRoleService.preferred_roles(question):

            selected = ArchitectureRoleService.select(
                question=question,
                scored=scored,
                top_k=top_k
            )

        elif broad_question:

            selected = []

            remaining = list(scored)

            file_counts = {}

            while remaining and len(selected) < top_k:

                best = max(
                    remaining,
                    key=lambda chunk: (
                        chunk["selection_score"]
                        - 0.20 * file_counts.get(
                            chunk["file_path"],
                            0
                        )
                    )
                )

                selected.append(best)

                remaining.remove(best)

                path = best["file_path"]

                file_counts[path] = (
                    file_counts.get(path, 0) + 1
                )

        else:

            selected = scored[:top_k]

        return [
            {
                **chunk,
                "selection_rank": rank
            }
            for rank, chunk in enumerate(
                selected,
                start=1
            )
        ]
