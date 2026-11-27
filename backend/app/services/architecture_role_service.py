
import re
from pathlib import PurePosixPath

from app.services.code_tokenizer import CodeTokenizer


class ArchitectureRoleService:

    ROLE_TERMS = {
        "entrypoint": {
            "main", "entrypoint", "bootstrap", "startup",
            "initialize", "initialization", "server"
        },
        "api": {
            "api", "router", "routes", "controller",
            "endpoint", "request", "response"
        },
        "frontend": {
            "frontend", "component", "components",
            "view", "views", "ui", "jsx", "tsx"
        },
        "orchestration": {
            "graph", "workflow", "pipeline",
            "orchestration", "state", "transition"
        },
        "routing": {
            "router", "routing", "classifier",
            "classification", "dispatch"
        },
        "planning": {
            "planner", "planning", "plan"
        },
        "retrieval": {
            "search", "retrieval", "retriever"
        },
        "ranking": {
            "ranker", "ranking", "rerank", "fusion"
        },
        "verification": {
            "verifier", "verification",
            "validator", "validation"
        },
        "generation": {
            "answer", "generator", "generation",
            "completion"
        },
        "integration": {
            "llm", "inference", "provider",
            "integration", "client"
        },
        "embedding": {
            "embedding", "embeddings",
            "encoder", "vectorizer"
        },
        "storage": {
            "database", "vectorstore", "storage",
            "persistence", "chroma", "repository",
            "dao"
        },
        "ingestion": {
            "upload", "import", "extract",
            "ingestion", "archive"
        },
        "parsing": {
            "parser", "parsing", "scanner",
            "chunk", "chunking"
        },
        "service": {
            "service", "services", "business"
        },
        "configuration": {
            "config", "configuration",
            "settings", "dependencies"
        },
        "documentation": {
            "readme", "documentation"
        }
    }

    AGENT_ROLES = (
        "orchestration", "routing", "planning",
        "retrieval", "ranking", "verification",
        "generation"
    )

    INGESTION_ROLES = (
        "api", "ingestion", "service", "parsing",
        "embedding", "storage"
    )

    ARCHITECTURE_ROLES = (
        "entrypoint", "api", "frontend",
        "orchestration", "service", "routing",
        "retrieval", "verification", "generation",
        "embedding", "storage", "integration"
    )

    OVERVIEW_ROLES = (
        "documentation", "entrypoint", "frontend",
        "api", "service", "orchestration",
        "integration", "storage"
    )

    @classmethod
    def preferred_roles(cls, question):

        normalized = question.lower()

        if re.search(
            r"\b(agentic|agents?|rag|langgraph)\b",
            normalized
        ):
            return cls.AGENT_ROLES

        if re.search(
            r"\b(upload\w*|ingest\w*|index\w*|import\w*)\b",
            normalized
        ):
            return cls.INGESTION_ROLES

        if re.search(
            r"\b(purpose|overview|functionality)\b",
            normalized
        ):
            return cls.OVERVIEW_ROLES

        if re.search(
            r"\b(architectur\w*|components|system design)\b",
            normalized
        ):
            return cls.ARCHITECTURE_ROLES

        return ()

    @classmethod
    def detect_roles(cls, chunk):

        path = (
            chunk.get("relative_path")
            or chunk.get("file_path", "")
        ).replace("\\", "/")

        file = PurePosixPath(path)

        name_tokens = set(
            CodeTokenizer.query_tokens(file.stem)
        )

        path_tokens = set(
            CodeTokenizer.query_tokens(path)
        )

        content = chunk.get("content", "")

        content_tokens = set(
            CodeTokenizer.query_tokens(content)
        )

        scores = {}

        for role, terms in cls.ROLE_TERMS.items():

            name_matches = len(name_tokens & terms)
            path_matches = len(path_tokens & terms)
            content_matches = len(content_tokens & terms)

            score = (
                3.0 * min(name_matches, 2)
                + 1.0 * min(path_matches, 2)
                + 0.5 * min(content_matches, 4)
            )

            if score >= 3.0:
                scores[role] = score

        return scores

    @staticmethod
    def implementation_signal(chunk):

        content = chunk.get("content", "")

        patterns = (
            r"(?m)^\s*(?:async\s+)?def\s+\w+",
            r"(?m)^\s*class\s+\w+",
            r"(?m)^\s*(?:export\s+)?function\s+\w+",
            r"(?m)^\s*@\w+\.(?:get|post|put|delete|patch)",
            r"\b(?:add_node|add_edge|add_conditional_edges)\s*\(",
            r"\b(?:fetch|encode|connect|execute)\s*\("
        )

        matches = sum(
            bool(re.search(pattern, content))
            for pattern in patterns
        )

        return min(matches * 0.04, 0.16)

    @classmethod
    def select(cls, question, scored, top_k):

        preferred = cls.preferred_roles(question)

        if not preferred:
            return None

        remaining = []

        for chunk in scored:

            remaining.append({
                **chunk,
                "architecture_roles": cls.detect_roles(chunk),
                "implementation_signal":
                    cls.implementation_signal(chunk)
            })

        selected = []
        covered = set()
        file_counts = {}

        def choose(chunk):

            selected.append(chunk)
            remaining.remove(chunk)

            path = chunk["file_path"]

            file_counts[path] = (
                file_counts.get(path, 0) + 1
            )

            covered.update(
                role
                for role in chunk["architecture_roles"]
                if role in preferred
            )

        # First pass: reserve evidence for distinct roles.
        for role in preferred:

            if len(selected) >= top_k:
                break

            if role in covered:
                continue

            eligible = [
                chunk for chunk in remaining
                if chunk["architecture_roles"].get(role, 0) >= 4
                and file_counts.get(chunk["file_path"], 0) == 0
            ]

            if not eligible:
                continue

            best = max(
                eligible,
                key=lambda chunk: (
                    chunk["selection_score"]
                    + 0.08 * min(
                        chunk["architecture_roles"][role],
                        8
                    )
                    + chunk["implementation_signal"]
                )
            )

            choose(best)

        # Second pass: fill remaining slots using
        # relevance, implementation and file diversity.
        while remaining and len(selected) < top_k:

            def score(chunk):

                roles = chunk["architecture_roles"]

                new_roles = (
                    set(roles)
                    & set(preferred)
                ) - covered

                return (
                    chunk["selection_score"]
                    + chunk["implementation_signal"]
                    + 0.12 * min(len(new_roles), 2)
                    - 0.30 * file_counts.get(
                        chunk["file_path"], 0
                    )
                )

            best = max(remaining, key=score)

            choose(best)

        print(
            "[ArchitectureRoles] Detected coverage:",
            sorted(covered)
        )

        return selected
