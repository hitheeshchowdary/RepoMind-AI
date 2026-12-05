from app.services.evidence_quality_service import EvidenceQualityService
import re
from app.services.hierarchical_evidence import HierarchicalEvidence

from app.services.exact_search_service import ExactSearchService


class QueryExpansionService:
    """
    Deterministic query expansion for broad
    software repository questions.

    Does not require an LLM or external API.
    """

    MAX_QUERIES = 9

    ARCHITECTURE_QUERIES = (
        "application entry point startup initialization configuration",
        "API routes controllers endpoints request response handling",
        "frontend application components API client communication",
        "service classes business logic implementation",
        "workflow orchestration graph nodes routing state transitions",
        "database persistence models storage implementation",
        "external integrations inference clients model services",
        "repository ingestion parsing processing indexing",
    )

    RULES = (
        (
            r"\b(upload\w*|ingest\w*|index\w*|import\w*)\b",
            (
                "upload endpoint archive extraction repository import",
                "repository parsing file scanning source code",
                "chunk generation embeddings vector storage",
            )
        ),
        (
            r"\b(architectur\w*|overview|components|system design)\b",
            (
                "application entry point initialization configuration",
                "API routes request handling frontend backend",
                "service classes business logic data processing",
                "storage database external integrations orchestration",
            )
        ),
        (
            r"\b(workflow|pipeline|data flow)\b",
            (
                "request entry point API processing",
                "service orchestration processing stages",
                "data transformation storage response generation",
            )
        ),
        (
            r"\b(embedding\w*|vectoriz\w*)\b",
            (
                "embedding model initialization text encoding",
                "chunk content vector generation",
                "vector database storage similarity search",
            )
        ),
        (
            r"\b(retrieval|semantic search|similarity search)\b",
            (
                "query embedding vector similarity search",
                "candidate retrieval filtering ranking",
                "retrieved evidence context generation",
            )
        ),
        (
            r"\b(agentic|agent\w*|orchestrat\w*)\b",
            (
                "agent graph nodes edges state routing",
                "query planning tool execution evidence retrieval",
                "verification retry conditional transitions",
            )
        ),
        (
            r"\b(authenticat\w*|authoriz\w*|login|security)\b",
            (
                "authentication authorization implementation",
                "credential validation access control middleware",
            )
        ),
        (
            r"\b(database|persistence|storage)\b",
            (
                "database initialization connection configuration",
                "data persistence read write query operations",
            )
        ),
    )

    def expand(
        self,
        question: str,
        question_type: str | None = None
    ) -> list[str]:

        if not question or not question.strip():
            return []

        question = question.strip()

        targets = ExactSearchService.extract_targets(
            question
        )

        # Preserve specific identifiers and filenames.
        if targets["filenames"] or targets["symbols"]:
            return [question]

        if question_type in (
            "project_structure",
            "file_question"
        ):
            return [question]

        queries = [question]
        if HierarchicalEvidence.enabled():
            generic = HierarchicalEvidence.queries(question)
            if generic:
                return list(dict.fromkeys([question, *generic]))[:self.MAX_QUERIES]
        topic = EvidenceQualityService.topic(question)
        if topic == "api":
            return [question, "HTTP route endpoint controller request response handler", "API router registration application startup middleware", "API authentication authorization request validation"]
        if topic == "parsing":
            return [question, "parser source file read extraction implementation", "repository traversal file scanning supported extensions", "parse syntax tree functions classes imports", "archive extraction ingestion chunk generation"]

        if re.search(
            r"\b(agentic|agents?|rag|langgraph)\b",
            question.lower()
        ):
            return list(dict.fromkeys([
                question,
                "agent graph workflow nodes edges transitions",
                "question classification routing agent selection",
                "query planning search strategy",
                "code search retrieval evidence candidates",
                "evidence ranking filtering relevance",
                "evidence verification sufficiency retry",
                "answer generation grounding prompt response"
            ]))[:self.MAX_QUERIES]

        if question_type in {
            "architecture",
            "repository_overview"
        }:
            return list(dict.fromkeys([
                question,
                *self.ARCHITECTURE_QUERIES
            ]))[:self.MAX_QUERIES]

        normalized = question.lower()

        for pattern, expansions in self.RULES:

            if not re.search(pattern, normalized):
                continue

            for expansion in expansions:

                if expansion not in queries:
                    queries.append(expansion)

                if len(queries) >= self.MAX_QUERIES:
                    return queries

        return queries
