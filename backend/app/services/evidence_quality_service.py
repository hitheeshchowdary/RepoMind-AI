import re
from pathlib import PurePosixPath


class EvidenceQualityService:
    """Repository-independent evidence hygiene and narrowly scoped intent rules."""

    TOPICS = {
        "api": r"\b(api layer|api routes?|api endpoints?|endpoints?|controllers?|http routes?)\b",
        "parsing": r"\b(pars(?:e|er|ers|ing)|data extraction|source extraction)\b",
    }
    PATH_TERMS = {
        "api": {"api", "apis", "route", "routes", "router", "routers", "controller", "controllers", "endpoint", "endpoints", "view", "views", "server", "main", "app"},
        "parsing": {"parse", "parser", "parsers", "parsing", "extract", "extraction", "reader", "scanner", "lexer", "tokenizer", "ast", "ingest", "ingestion", "upload"},
    }
    CODE_PATTERNS = {
        "api": r"@\w+(?:\.\w+)*\.(?:get|post|put|patch|delete|route)\s*\(|\b(?:APIRouter|include_router|urlpatterns|Route|RequestMapping|GetMapping|PostMapping)\b|\b(?:app|router)\.(?:get|post|put|patch|delete|use)\s*\(",
        "parsing": r"\b(?:ast\.parse|ast\.walk|os\.walk|parse_python_source|read_file|read_text|extractall|parse_repository)\s*\(|\b(?:def|function|class)\s+\w*(?:pars|extract|scan|read|tokeniz)\w*\b",
    }

    @classmethod
    def topic(cls, question):
        for name, pattern in cls.TOPICS.items():
            if re.search(pattern, question, re.I):
                return name
        return None

    @staticmethod
    def inventory_intent(question):
        q = question.strip().lower().rstrip('?.!')
        # Narrow list requests only; coverage/behavior questions still use RAG.
        if re.fullmatch(r"(?:what|which) (?:automated |unit |integration )?tests (?:are (?:already )?available|exist|are present)(?: in (?:this|the) (?:project|repository|repo|codebase))?", q) or re.fullmatch(r"list (?:the |all )?(?:available )?test files(?: in (?:this|the) (?:project|repository|repo|codebase))?", q):
            return "test_inventory"
        if re.fullmatch(r"how is the python code organized(?: across| in) (?:this|the) (?:repository|project|repo|codebase)", q) or re.fullmatch(r"list (?:the |all )?python (?:files|modules)(?: in (?:this|the) (?:repository|project|repo|codebase))?", q):
            return "python_inventory"
        return None

    @staticmethod
    def path(chunk):
        return str(chunk.get("relative_path") or chunk.get("file_path") or "").replace("\\", "/")

    @classmethod
    def artifact(cls, chunk):
        path = cls.path(chunk).casefold()
        # Narrow known generated outputs; not blanket exclusions of data/evaluation.
        return bool(re.search(r"(?:^|/)(?:evaluation/(?:evaluation_results|benchmark_results)\.json|data/repositories\.json)$", path))

    @classmethod
    def echo(cls, question, chunk):
        q = " ".join(question.casefold().strip().rstrip('?').split())
        if len(q) < 15:
            return False
        content = str(chunk.get("content", ""))
        # Quoted question literals are not evidence of implementation.
        return any(q in " ".join(m.group(1).casefold().split()) for m in re.finditer(r"[\"'`]([^\"'`\n]{15,300})[\"'`]", content))

    @classmethod
    def implementation_score(cls, topic, chunk):
        if not topic:
            return 0.0
        path = cls.path(chunk).casefold()
        parts = set(re.findall(r"[a-z]+", path))
        suffix = PurePosixPath(path).suffix
        if suffix not in {".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".cs", ".rb", ".php", ".rs", ".cpp", ".c"}:
            return 0.0
        if cls.is_test(path):
            return 0.0
        score = 0.0
        if parts & cls.PATH_TERMS[topic]:
            score += 0.22
        if re.search(cls.CODE_PATTERNS[topic], str(chunk.get("content", "")), re.I):
            score += 0.38
        return score

    @staticmethod
    def is_test(path):
        p = PurePosixPath(path.replace("\\", "/").casefold())
        n = p.name
        return (n == "test.py" or n.startswith("test_") or n.endswith("_test.py") or n.endswith("_test.go") or ".test." in n or ".spec." in n or n.endswith(("test.java", "tests.cs", "test.cs")) or (any(x in {"tests", "__tests__", "spec"} for x in p.parts[:-1]) and p.suffix in {".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".cs", ".rb", ".php"} and n not in {"__init__.py", "conftest.py"}))

    @classmethod
    def inventory(cls, files, intent, repository_name=None):
        paths = set()
        for f in files:
            if not isinstance(f, dict):
                continue
            path = f.get("relative_path")
            if not isinstance(path, str) or not path:
                stored = f.get("path")
                if not isinstance(stored, str) or not isinstance(repository_name, str):
                    continue
                if not re.fullmatch(r"repo_[a-f0-9]{32}", repository_name):
                    continue
                prefix = f"uploads/extracted/{repository_name}/"
                stored = stored.replace("\\", "/")
                if not stored.startswith(prefix):
                    continue
                path = stored[len(prefix):]
            path = path.replace("\\", "/")
            if path.startswith("/") or ":" in path or any(p in {"", ".", ".."} for p in path.split("/")):
                continue
            if intent == "test_inventory" and cls.is_test(path):
                paths.add(path)
            elif intent == "python_inventory" and path.lower().endswith(".py"):
                paths.add(path)
        paths = sorted(paths)
        # Display only indexed inventory, never claim executed tests or coverage.
        safe = lambda s: s.replace("`", "′").replace("\n", " ").replace("\r", " ")
        if intent == "test_inventory":
            title = f"Found {len(paths)} indexed test-file candidates."
            note = "Identified by file naming and directory conventions; this does not establish test execution or coverage."
        else:
            title = f"Found {len(paths)} indexed Python files, organized by directory."
            note = "This is the indexed file inventory, not an inference about module responsibilities."
        groups = {}
        for path in paths:
            p = PurePosixPath(path)
            groups.setdefault(str(p.parent), []).append(p.name)
        lines = [title, "", note]
        remaining = 150
        for directory, names in sorted(groups.items()):
            if remaining <= 0:
                break
            lines += ["", f"**`{safe(directory)}`** ({len(names)} files)"]
            for name in names[:remaining]:
                lines.append(f"- `{safe(name)}`")
            remaining -= len(names)
        if len(paths) > 150:
            lines += ["", "Showing the first 150 files. Use the file explorer for the full inventory."]
        return "\n".join(lines)
