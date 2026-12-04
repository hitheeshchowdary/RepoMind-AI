from app.services.evidence_quality_service import EvidenceQualityService
from app.agents.state import AgentState
from app.services.code_tokenizer import CodeTokenizer
from app.services.exact_search_service import ExactSearchService


class EvidenceVerifier:

    PLANNED_MARKERS = {
        "future work",
        "planned architecture",
        "will be introduced",
        "coming soon",
        "next version"
    }

    GENERIC_TERMS = {
        "explain", "describe", "complete",
        "work", "works", "working",
        "project", "repository", "system",
        "code", "implementation", "function",
        "class", "method", "information",
        "details", "used", "using",
        "use", "uses", "technology", "technologies",
        "support", "supports", "supported",
        "feature", "features", "include", "includes",
        "contain", "contains"
    }

    def __init__(self):

        self.tokenizer = CodeTokenizer()

    def verify(self, state: AgentState) -> AgentState:

        question = state["question"]

        question_type = state.get(
            "question_type",
            "general"
        )

        chunks = state.get(
            "retrieved_chunks",
            []
        )

        targets = ExactSearchService.extract_targets(
            question
        )

        filenames = set(targets["filenames"])

        symbols = set(targets["symbols"])

        query_tokens = (
            set(self.tokenizer.query_tokens(question))
            - self.GENERIC_TERMS
        )

        topic = EvidenceQualityService.topic(question)
        valid = []

        matched_terms = set()

        exact_definition_found = False

        for chunk in chunks:

            if (
                chunk.get("repository_name")
                != state["repository_name"]
            ):
                continue

            content = chunk.get("content", "")

            if not content.strip():
                continue

            filename = chunk.get(
                "file_name",
                ""
            ).lower()

            if filenames and filename not in filenames:
                continue

            content_tokens = set(
                self.tokenizer.query_tokens(
                    content + " " + filename
                )
            )

            overlap = query_tokens & content_tokens

            definitions = {
                symbol
                for symbol in symbols
                if ExactSearchService.definition_matches(
                    content,
                    symbol
                )
            }

            references = {
                symbol
                for symbol in symbols
                if ExactSearchService.reference_matches(
                    content,
                    symbol
                )
            }

            context_targets = set(
                chunk.get("symbol_context_targets", [])
            )

            symbol_continuation = bool(
                symbols & context_targets
            )

            if symbols and not (
                definitions
                or references
                or symbol_continuation
            ):
                continue

            if definitions:
                exact_definition_found = True

            # Planned documentation is not proof
            # of current implementation.

            is_planned_documentation = (
                filename.endswith(".md")
                and any(
                    marker in content.lower()
                    for marker in self.PLANNED_MARKERS
                )
            )

            if (
                is_planned_documentation
                and question_type in {
                    "architecture",
                    "repository_overview"
                }
                and not filenames
            ):
                continue

            matched_terms.update(overlap)

            valid.append(chunk)

        unique_files = {
            chunk["file_path"]
            for chunk in valid
        }

        coverage = (
            len(matched_terms) / len(query_tokens)
            if query_tokens
            else 0.0
        )

        # Explicit targets require target evidence.
        # Broad questions require multi-file context.

        if not valid:

            sufficient = False

        elif filenames:

            sufficient = True

        elif symbols:

            sufficient = exact_definition_found

        elif topic:
            sufficient = any(
                EvidenceQualityService.implementation_score(topic, chunk) >= 0.38
                for chunk in valid
            )

        elif question_type == "architecture":

            sufficient = (
                len(valid) >= 4
                and len(unique_files) >= 3
            )

        elif question_type == "repository_overview":

            sufficient = (
                len(valid) >= 3
                and len(unique_files) >= 2
            )

        elif question_type == "technology":

            sufficient = (
                bool(matched_terms)
                or len(unique_files) >= 2
            )

        else:

            sufficient = (
                bool(query_tokens)
                and coverage >= 0.60
            )

        status = (
            "sufficient"
            if sufficient
            else "insufficient"
        )

        summary = (
            f"Evidence chunks: {len(valid)}; "
            f"Unique files: {len(unique_files)}; "
            f"Question term coverage: {coverage:.2f}; "
            f"Unmatched terms: "
            f"{sorted(query_tokens - matched_terms)}; "
            f"Exact definition: {exact_definition_found}."
        )

        print(
            f"[EvidenceVerifier] Status: {status}"
        )

        print(
            f"[EvidenceVerifier] {summary}"
        )

        return {
            **state,
            "retrieved_chunks": valid,
            "verification_status": status,
            "evidence_summary": summary
        }


evidence_verifier = EvidenceVerifier()


def evidence_verifier_node(
    state: AgentState
) -> AgentState:

    return evidence_verifier.verify(state)
