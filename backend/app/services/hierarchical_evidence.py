"""Bounded file-aware discovery using existing authoritative repository chunks."""
import os
import re
from collections import defaultdict
from app.services.code_tokenizer import CodeTokenizer
from app.services.evidence_quality_service import EvidenceQualityService


class HierarchicalEvidence:
    MAX_FILES = 4
    MAX_CHUNKS_PER_FILE = 2
    FRAME = {"project", "repository", "repo", "codebase", "code", "system", "work", "works", "working", "implementation", "internally", "happens", "before", "after", "mechanisms", "mechanism", "explain", "describe", "handled", "handle", "process", "used", "using", "use", "components", "component", "architecture", "overview"}
    CONCEPTS = (
        {"authentication", "authenticate", "login", "signin", "credential", "password", "session", "identity"},
        {"authorization", "authorize", "permission", "ownership", "access", "policy"},
        {"storage", "database", "persistence", "persist", "sqlite", "volume"},
        {"communication", "request", "response", "http", "fetch", "endpoint", "client", "transport"},
        {"validation", "validate", "check", "checked", "verify", "verification"},
        {"archive", "zip", "extract", "extraction", "unpack"},
        {"analysis", "analyze", "analyzer", "scanner", "scan", "detect", "detection"},
    )

    @staticmethod
    def enabled():
        return os.getenv("HIERARCHICAL_RETRIEVAL_ENABLED", "false").strip().lower() == "true"

    @classmethod
    def terms(cls, text):
        text = re.sub(r"(?<=\w)['’]s\b", "", text)
        tokens = set(CodeTokenizer.query_tokens(text)) - cls.FRAME
        return {t[:-1] if len(t)>4 and t.endswith("s") and not t.endswith(("ss", "us", "is")) else t for t in tokens if len(t)>1}

    @classmethod
    def facets(cls, question):
        # Group related terms rather than counting synonyms as independent requirements.
        out = []
        for term in sorted(cls.terms(question)):
            group = next((g for g in cls.CONCEPTS if term in g), {term})
            if group not in out:
                out.append(group)
        return out

    @classmethod
    def coverage(cls, facets, text):
        tokens = cls.terms(text)
        return sum(bool(group & tokens) for group in facets) / max(1, len(facets))

    @classmethod
    def queries(cls, question):
        # Preserve original question; bounded generic expansions contain no repository filenames.
        terms = cls.terms(question)
        out = []
        for group in cls.CONCEPTS:
            if group & terms:
                out.append(question + " " + " ".join(sorted(group)))
        return out[:3]

    @classmethod
    def discover(cls, question, chunks, repository_name):
        facets = cls.facets(question)
        if not facets:
            return []
        wants_tests = bool(re.search(r"\b(test\w*|specification)\b", question, re.I))
        wants_eval = bool(re.search(r"\b(evaluation|benchmark\w*|metrics)\b", question, re.I))
        by_file = defaultdict(list)
        for chunk in chunks:
            if chunk.get("repository_name") != repository_name:
                raise RuntimeError("Repository evidence mismatch.")
            path = EvidenceQualityService.path(chunk)
            if not path or EvidenceQualityService.artifact(chunk) or EvidenceQualityService.echo(question, chunk):
                continue
            if not wants_tests and EvidenceQualityService.is_test(path):
                continue
            if not wants_eval and "/evaluation/" in "/" + path.lower():
                continue
            if path.lower().rsplit("/", 1)[-1] in {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "cargo.lock", "pipfile.lock"}:
                continue
            content = str(chunk.get("content", ""))
            if not content.strip():
                continue
            # Long quoted prose can match a question without implementing it.
            # Used only for ranking; original source and line coordinates are untouched.
            signal = re.sub(r'"[^"\n]{35,}"', " ", content)
            path_score = cls.coverage(facets, path)
            code_score = cls.coverage(facets, signal)
            if code_score == 0:
                continue
            score = .55 * code_score + .45 * path_score
            by_file[path].append((score, chunk))
        ranked = []
        for path, rows in by_file.items():
            rows.sort(key=lambda item: (-item[0], item[1]["chunk_id"]))
            ranked.append((rows[0][0], path, rows))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        result = []
        for score, path, rows in ranked[:cls.MAX_FILES]:
            for local, chunk in rows[:cls.MAX_CHUNKS_PER_FILE]:
                result.append({**chunk, "file_discovery_score": score, "file_chunk_score": local})
        return result
