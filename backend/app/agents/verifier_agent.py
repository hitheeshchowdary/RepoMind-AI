import os
import re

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

    @classmethod
    def normalized_terms(cls, text):
        text = re.sub(r"(?<=\w)['’]s\b", "", text)
        frame = cls.GENERIC_TERMS | {"s", "before", "after", "internally", "application", "mechanisms", "already"}
        terms = set(CodeTokenizer.query_tokens(text)) - frame
        def normalize(token):
            if len(token) > 4 and token.endswith("ies"):
                return token[:-3] + "y"
            if len(token) > 4 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
                return token[:-1]
            return token
        return {normalize(t) for t in terms}

    @staticmethod
    def enabled():
        return os.getenv("NORMALIZED_VERIFIER_ENABLED", "false").strip().lower() == "true"

    def verify(self, state: AgentState) -> AgentState:
        if self.enabled():
            return self.verify_normalized(state)
        return self.verify_legacy(state)

    def verify_normalized(self, state: AgentState) -> AgentState:
        # Preserve the repository and explicit-file filtering of the original verifier.
        question = state["question"]
        targets = ExactSearchService.extract_targets(question)
        if targets["filenames"]:
            return self.verify_legacy(state)
        qtype = state.get("question_type", "general")
        terms = self.normalized_terms(question)
        quoted = set(re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)`", question))
        required = {t.lower() for t in re.findall(r"\b(?:[A-Z]{2,}[A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)\b", question)}
        required.update(t.lower() for t in quoted)
        valid, matched, raw, paths = [], set(), set(), set()
        topic = EvidenceQualityService.topic(question)
        topic_supported = not topic
        for chunk in state.get("retrieved_chunks", []):
            if chunk.get("repository_name") != state["repository_name"]:
                continue
            content = chunk.get("content", "")
            if not content.strip():
                continue
            path = EvidenceQualityService.path(chunk)
            if EvidenceQualityService.artifact(chunk) or EvidenceQualityService.echo(question, chunk):
                continue
            if path.lower().endswith(".md") and any(m in content.lower() for m in self.PLANNED_MARKERS):
                continue
            if EvidenceQualityService.is_test(path) and not re.search(r"\btests?\b", question, re.I):
                continue
            combined = content + " " + path
            overlap = terms & self.normalized_terms(combined)
            if not overlap and not any(ExactSearchService.reference_matches(content, t) for t in quoted):
                continue
            valid.append(chunk)
            matched.update(overlap)
            raw.update(CodeTokenizer.query_tokens(combined))
            paths.add(path)
            if topic and EvidenceQualityService.implementation_score(topic, chunk) >= 0.38:
                topic_supported = True
        coverage = len(matched) / len(terms) if terms else 0.0
        # Explicit technical names must actually occur; file count cannot substitute.
        enough = bool(valid and terms and coverage >= 0.60 and required <= raw and topic_supported)
        if qtype in {"architecture", "repository_overview"}:
            enough = enough and len(paths) >= 2
        status = "sufficient" if enough else "insufficient"
        summary = (f"Evidence chunks: {len(valid)}; Unique files: {len(paths)}; "
                   f"Question term coverage: {coverage:.2f}; Unmatched terms: {sorted(terms-matched)}; "
                   f"Missing explicit targets: {sorted(required-raw)}.")
        print(f"[EvidenceVerifier] Status: {status}; {summary}")
        return {**state, "retrieved_chunks": valid, "verification_status": status, "evidence_summary": summary}

    def verify_legacy(self, state: AgentState) -> AgentState:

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
