"""Experimental, bounded evidence enrichment; never executes repository code."""
import ast
import os
import re
import textwrap
from app.services.hierarchical_evidence import HierarchicalEvidence
from app.services.evidence_quality_service import EvidenceQualityService


class GroundedEvidence:
    @staticmethod
    def enabled():
        return os.getenv("GROUNDED_EVIDENCE_ENABLED", "false").strip().lower() == "true"

    @classmethod
    def extra_budget(cls, question_type):
        return (4 if question_type in {"architecture", "repository_overview"} else 2) if cls.enabled() else 0

    @classmethod
    def complement(cls, question, selected, candidates, repository_name, question_type):
        budget = cls.extra_budget(question_type)
        if not budget or not selected:
            return selected
        facets = HierarchicalEvidence.facets(question)
        if not facets:
            return selected
        if any(c.get("repository_name") != repository_name for c in selected):
            raise RuntimeError("Repository evidence mismatch.")
        paths = {EvidenceQualityService.path(c) for c in selected}
        ids = {c["chunk_id"] for c in selected}
        rows = []
        for c in candidates:
            if c.get("repository_name") != repository_name:
                raise RuntimeError("Repository evidence mismatch.")
            path = EvidenceQualityService.path(c)
            if c["chunk_id"] in ids or path not in paths or EvidenceQualityService.artifact(c) or EvidenceQualityService.echo(question, c):
                continue
            if EvidenceQualityService.is_test(path):
                continue
            content = c.get("content", "")
            start, end = c.get("start_line"), c.get("end_line")
            if type(start) is not int or type(end) is not int or start < 1 or end < start:
                continue
            coverage = HierarchicalEvidence.coverage(facets, content)
            if not coverage:
                continue
            structural = bool(re.search(r"\b(?:def|class|return|raise|await|import|function|const|SELECT|INSERT|CREATE)\b", content))
            if not structural:
                continue
            rows.append((coverage, path, start, c))
        rows.sort(key=lambda x: (-x[0], x[1], x[2], x[3]["chunk_id"]))
        result = list(selected)
        used = set()
        for _, path, start, c in rows:
            if path in used:
                continue
            # Avoid mostly overlapping source windows, including newly added windows.
            end = c["end_line"]
            if any(EvidenceQualityService.path(p) == path and type(p.get("start_line")) is int and type(p.get("end_line")) is int and max(0, min(end,p["end_line"])-max(start,p["start_line"])+1) > (end-start+1)/2 for p in result):
                continue
            result.append({**c, "selection_rank": len(result)+1})
            used.add(path)
            if len(used) >= budget:
                break
        return result

    @staticmethod
    def declarations(chunk):
        """Only parse syntactically complete Python chunks. No execution or value extraction."""
        path = EvidenceQualityService.path(chunk)
        start = chunk.get("start_line")
        if not path.lower().endswith(".py") or type(start) is not int or start < 1 or chunk.get("end_line") is None:
            return []
        content = chunk.get("content", "")
        if len(content) > 20000 or chunk["end_line"] - start + 1 != len(content.split("\n")):
            return []
        try:
            tree = ast.parse(textwrap.dedent(content))
        except (SyntaxError, ValueError, RecursionError):
            return []
        facts = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                label = "class" if isinstance(node, ast.ClassDef) else "function"
                facts.append(f"Line {start+node.lineno-1}: {label} declaration {node.name}")
            elif isinstance(node, ast.Import):
                facts.append(f"Line {start+node.lineno-1}: import {', '.join(a.name for a in node.names)}")
            elif isinstance(node, ast.ImportFrom):
                facts.append(f"Line {start+node.lineno-1}: from {'.'*node.level}{node.module or ''} import {', '.join(a.name for a in node.names)}")
        return facts[:6]
