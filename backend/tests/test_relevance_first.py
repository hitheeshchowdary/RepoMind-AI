import unittest
from unittest.mock import patch
from app.services.adaptive_evidence import AdaptiveEvidence

class RelevanceFirstTests(unittest.TestCase):
    def row(self, i, path, text, score):
        return {"chunk_id": str(i), "file_path": path, "content": text,
                "selection_score": score, "pre_rerank_score": score}

    def test_distinct_spans_can_share_file(self):
        rows = [self.row(1, "account.py", "def validate(): return credentials", .95),
                self.row(2, "account.py", "def issue(): return session", .92),
                self.row(3, "other.py", "def render(): return html", .4)]
        with patch.dict("os.environ", {"RELEVANCE_FIRST_ENABLED": "true"}):
            self.assertEqual([r["chunk_id"] for r in AdaptiveEvidence.select("login", rows, 2)], ["1", "2"])

    def test_duplicate_content_is_penalized(self):
        rows = [self.row(1, "a.py", "def validate(): return credentials", .95),
                self.row(2, "a.py", "def validate(): return credentials", .94),
                self.row(3, "b.py", "def issue(): return session", .88)]
        with patch.dict("os.environ", {"RELEVANCE_FIRST_ENABLED": "true"}):
            self.assertEqual([r["chunk_id"] for r in AdaptiveEvidence.select("login", rows, 2)], ["1", "3"])

    def test_flag_off_retains_legacy(self):
        rows = [self.row(1, "a.py", "alpha", .95), self.row(2, "a.py", "beta", .92),
                self.row(3, "b.py", "gamma", .9)]
        with patch.dict("os.environ", {"RELEVANCE_FIRST_ENABLED": "false"}):
            self.assertFalse(AdaptiveEvidence.relevance_first_enabled())
            self.assertEqual([r["chunk_id"] for r in AdaptiveEvidence.select("explain", rows, 2)], ["1", "2"])

    def test_noise_penalty_preserved(self):
        rows = [self.row(1, "tests/test_login.py", "login test", .99),
                self.row(2, "account.py", "def login(): return session", .90)]
        with patch.dict("os.environ", {"RELEVANCE_FIRST_ENABLED": "true"}):
            self.assertEqual(AdaptiveEvidence.select("login", rows, 1)[0]["chunk_id"], "2")
