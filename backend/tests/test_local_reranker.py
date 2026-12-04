import os
import unittest
from unittest.mock import patch, Mock
from app.services.local_reranker import LocalReranker

class LocalRerankerTests(unittest.TestCase):
    def setUp(self):
        self.saved = LocalReranker._model, LocalReranker._failed
        LocalReranker._failed = False
        LocalReranker._model = Mock()
        self.rows = [{"chunk_id": str(i), "file_name": f"f{i}.py", "content": f"code {i}", "selection_score": 1-i/10} for i in range(3)]

    def tearDown(self):
        LocalReranker._model, LocalReranker._failed = self.saved

    @patch.dict(os.environ, {"RERANK_ENABLED": "false"})
    def test_disabled_unchanged(self):
        self.assertIs(LocalReranker.rerank("question", self.rows), self.rows)
        LocalReranker._model.predict.assert_not_called()

    @patch.dict(os.environ, {"RERANK_ENABLED": "true"})
    def test_learned_rank_promotes_candidate(self):
        LocalReranker._model.predict.return_value = [0, 1, 5]
        out = LocalReranker.rerank("question", self.rows)
        self.assertEqual(out[0]["chunk_id"], "2")
        self.assertEqual(out[0]["content"], self.rows[2]["content"])
        self.assertNotIn("pre_rerank_score", self.rows[2])

    @patch.dict(os.environ, {"RERANK_ENABLED": "true"})
    def test_failure_falls_back(self):
        LocalReranker._model.predict.side_effect = RuntimeError("test")
        self.assertIs(LocalReranker.rerank("question", self.rows), self.rows)
        self.assertTrue(LocalReranker._failed)
        self.assertIs(LocalReranker.rerank("question", self.rows), self.rows)
        self.assertEqual(LocalReranker._model.predict.call_count, 1)

    @patch.dict(os.environ, {"RERANK_ENABLED": "true"})
    def test_nonfinite_falls_back(self):
        LocalReranker._model.predict.return_value = [0, float("nan"), 2]
        self.assertIs(LocalReranker.rerank("question", self.rows), self.rows)

    @patch.dict(os.environ, {"RERANK_ENABLED": "true"})
    def test_bound(self):
        rows = self.rows * 30
        LocalReranker._model.predict.return_value = list(range(48))
        self.assertEqual(len(LocalReranker.rerank("question", rows)), 48)
        self.assertEqual(len(LocalReranker._model.predict.call_args.args[0]), 48)
