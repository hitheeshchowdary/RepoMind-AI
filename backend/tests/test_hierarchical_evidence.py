import os
import unittest
from unittest.mock import patch
from app.services.hierarchical_evidence import HierarchicalEvidence as H


def row(cid, path, content, repo="repo_a"):
    return {"chunk_id": cid, "relative_path": path, "content": content, "repository_name": repo}


class HierarchicalEvidenceTests(unittest.TestCase):
    def test_flag_default_off(self):
        with patch.dict(os.environ, {"HIERARCHICAL_RETRIEVAL_ENABLED": "false"}):
            self.assertFalse(H.enabled())

    def test_grouped_synonyms(self):
        self.assertEqual(len(H.facets("How does authentication login work?")), 1)
        self.assertEqual(H.coverage(H.facets("authentication"), "def login():"), 1)

    def test_discover_implementation(self):
        rows = [row("a", "src/account.py", "def login(password): return session(password)"),
                row("b", "tests/test_account.py", "def test_login(): pass"),
                row("c", "src/theme.py", "def color(): pass")]
        result = H.discover("How does authentication work?", rows, "repo_a")
        self.assertEqual([r["chunk_id"] for r in result], ["a"])
        self.assertEqual(result[0]["content"], rows[0]["content"])
        self.assertNotIn("file_discovery_score", rows[0])

    def test_foreign_chunk_rejected(self):
        with self.assertRaises(RuntimeError):
            H.discover("database", [row("a", "src/db.py", "sqlite", "repo_b")], "repo_a")

    def test_bounded(self):
        rows = [row(str(i*10+j), f"src/db{i}.py", "database sqlite") for i in range(10) for j in range(5)]
        result = H.discover("database storage", rows, "repo_a")
        self.assertLessEqual(len(result), 8)
        self.assertLessEqual(len({r["relative_path"] for r in result}), 4)

    def test_generic_queries(self):
        q = "How does user authentication work?"
        self.assertTrue(all(x.startswith(q) for x in H.queries(q)))
        self.assertLessEqual(len(H.queries(q)), 3)

    def test_requested_tests(self):
        rows = [row("a", "tests/test_account.py", "def test_login(): pass")]
        self.assertEqual(len(H.discover("login tests", rows, "repo_a")), 1)
