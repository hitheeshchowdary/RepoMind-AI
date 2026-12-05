import os
import re
from collections import Counter
from app.services.code_tokenizer import CodeTokenizer
from app.services.evidence_quality_service import EvidenceQualityService


class AdaptiveEvidence:
    """Bounded, topic-independent evidence selection and recovery."""
    @staticmethod
    def enabled():
        return os.getenv("ADAPTIVE_RETRIEVAL_ENABLED", "false").strip().lower() == "true"

    @staticmethod
    def relevance_first_enabled():
        return os.getenv("RELEVANCE_FIRST_ENABLED", "false").strip().lower() == "true"

    @staticmethod
    def path(chunk):
        return EvidenceQualityService.path(chunk)

    @classmethod
    def pool(cls, rows, limit):
        # Diversify the shortlist before cross-encoding, not by forcing architecture roles.
        counts = Counter()
        primary, deferred = [], []
        for row in rows:
            path = cls.path(row)
            counts[path] += 1
            (primary if counts[path] <= 3 else deferred).append(row)
        return (primary + deferred)[:limit]

    @classmethod
    def select(cls, question, rows, top_k, wants_tests=False, wants_evaluation=False, wants_style=False, wants_dependencies=False):
        if not rows:
            return []
        # Use rank normalization: raw heuristic scores and reranker scores differ.
        # Restore noise penalties after learned reranking.
        relevance_first = cls.relevance_first_enabled()
        relevance = {}
        tokens = {}
        for i, row in enumerate(rows):
            key = row["chunk_id"]
            path = cls.path(row)
            score = 1 - i / max(1, len(rows)-1)
            if relevance_first and "pre_rerank_score" in row:
                # Fused reranker scores already share a bounded scale.
                score = float(row["selection_score"])
            if EvidenceQualityService.is_test(path) and not wants_tests:
                score -= .25
            if EvidenceQualityService.echo(question, row):
                score -= .35
            if path.lower().endswith((".css", ".scss")) and not wants_style:
                score -= .15
            if "/evaluation/" in "/" + path.lower() and not wants_evaluation:
                score -= .20
            if path.lower().rsplit("/", 1)[-1] in {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "cargo.lock", "pipfile.lock"} and not wants_dependencies:
                score -= .30
            relevance[key] = score
            tokens[key] = set(CodeTokenizer.query_tokens(str(row.get("content", ""))[:8000]))
        selected = []
        remaining = list(rows)
        counts = Counter()
        while remaining and len(selected) < top_k:
            def utility(row):
                key = row["chunk_id"]
                a = tokens[key]
                redundancy = 0.0
                for other in selected:
                    b = tokens[other["chunk_id"]]
                    redundancy = max(redundancy, len(a & b) / max(1, len(a | b)))
                if relevance_first:
                    # Penalize repeated content, not distinct implementation spans.
                    return .85 * relevance[key] - .15 * redundancy
                return .8 * relevance[key] - .2 * redundancy - .12 * counts[cls.path(row)]
            best = max(remaining, key=utility)
            selected.append(best)
            remaining.remove(best)
            counts[cls.path(best)] += 1
        return selected

    @staticmethod
    def focus_queries(question, existing):
        # Recover narrower concepts for broad natural-language questions.
        generic = {"project", "repository", "repo", "system", "code", "work", "works", "handled", "organized", "internally", "happens", "process", "describe", "explain", "implementation", "manage", "user", "users"}
        terms = [t for t in CodeTokenizer.query_tokens(question) if len(t) >= 4 and t not in generic]
        out = []
        seen = {q.casefold().strip() for q in existing}
        if len(terms) >= 2:
            for term in terms[:3]:
                query = term + " implementation"
                if query.casefold() not in seen:
                    out.append(query)
                    seen.add(query.casefold())
        return out[:2]

    @classmethod
    def dependency_queries(cls, question, selected, existing):
        # Follow local-looking import references from promising evidence.
        # These are search hints, not claims that a dependency exists.
        seen = {q.casefold().strip() for q in existing}
        own = {cls.path(row).rsplit("/", 1)[-1].casefold() for row in selected}
        hints = []
        for row in selected[:4]:
            path = cls.path(row)
            if EvidenceQualityService.is_test(path) or EvidenceQualityService.echo(question, row):
                continue
            content = str(row.get("content", ""))[:8000]
            if path.endswith(".py"):
                matches = re.findall(r"(?m)^\s*from\s+([.\w]+)\s+import\b", content)
                names = [m.rsplit(".", 1)[-1] + ".py" for m in matches if ("." in m and m.rsplit(".", 1)[-1])]
            elif path.endswith((".js", ".jsx", ".ts", ".tsx")):
                matches = re.findall(r'''(?:from\s*|import\s*\()\s*["'](\.[^"'\n]{1,160})["']''', content)
                names = [m.rsplit("/", 1)[-1] for m in matches]
            else:
                names = []
            for name in names:
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{1,100}", name) or name.casefold() in own:
                    continue
                query = name + " " + question
                if query.casefold() not in seen:
                    hints.append(query)
                    seen.add(query.casefold())
                if len(hints) == 2:
                    return hints
        return hints
