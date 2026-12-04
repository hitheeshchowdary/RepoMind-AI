import unittest
from unittest.mock import patch
from app.services.adaptive_evidence import AdaptiveEvidence

class AdaptiveEvidenceTests(unittest.TestCase):
    def row(self, i, path, content):
        return {"chunk_id": str(i), "file_path": path, "content": content}

    def test_pool_preserves_diversity(self):
        rows = [self.row(i, "a.py", "a") for i in range(8)] + [self.row(9, "b.py", "b")]
        self.assertIn(rows[-1], AdaptiveEvidence.pool(rows, 4))

    def test_relevance_and_noise(self):
        q = "How does password authentication work?"
        rows = [self.row(1, "suggestions.py", repr(q)), self.row(2, "auth.py", "def hash_password(password): return hasher.hash(password)"), self.row(3,"tests/test_auth.py", "assert password_authentication()"), self.row(4,"misc.py", "other"), self.row(5,"other.py", "irrelevant")]
        result = AdaptiveEvidence.select(q, rows, 2)
        self.assertEqual(result[0]["chunk_id"], "2")
        self.assertEqual(len(result), 2)

    def test_redundancy(self):
        rows = [self.row(1, "a.py", "def foo(): return value"), self.row(2, "a.py", "def foo(): return value"), self.row(3, "b.py", "def bar(): return result"), self.row(4, "c.py", "other"), self.row(5,"d.py","other")]
        result = AdaptiveEvidence.select("Explain foo", rows, 2)
        self.assertEqual([r["chunk_id"] for r in result], ["1", "3"])

    def test_focus_bounded(self):
        result = AdaptiveEvidence.focus_queries("How does the frontend communicate with the backend?", [])
        self.assertEqual(len(result), 2)
        self.assertEqual(AdaptiveEvidence.focus_queries("What is this project?", []), [])

    def test_dependency_hints_bounded(self):
        rows = [self.row(1, "client.py", "from app.services.auth_service import Service\nfrom app.services.storage import DB\nfrom app.extra import Extra")]
        result = AdaptiveEvidence.dependency_queries("Explain communication", rows, [])
        self.assertEqual(len(result), 2)
        self.assertTrue(result[0].startswith("auth_service.py "))

    def test_js_dependency_hints(self):
        rows = [self.row(1, "App.jsx", "import {api} from './services/apiClient.js';")]
        self.assertEqual(AdaptiveEvidence.dependency_queries("Explain requests", rows, []), ["apiClient.js Explain requests"])
