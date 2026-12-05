import importlib.util
from pathlib import Path
import unittest
import json

spec = importlib.util.spec_from_file_location('baseline', Path(__file__).resolve().parents[1] / 'evaluation' / 'run_intelligence_baseline.py')
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)

class BaselineTests(unittest.TestCase):
    def test_distinct_file_metrics(self):
        m = b.file_metrics(['a','a','b'], ['a','b'], 5)
        self.assertAlmostEqual(m['precision'], .4)
        self.assertEqual(m['recall'], 1)
        self.assertEqual(m['ndcg'], 1)
        self.assertEqual(m['mrr'], 1)
    def test_rank_and_miss(self):
        self.assertEqual(b.file_metrics(['x','a'], ['a'], 5)['mrr'], .5)
        self.assertEqual(b.file_metrics(['x'], ['a'], 5)['f1'], 0)
    def test_negative_labels(self):
        self.assertIsNone(b.file_metrics(['a'], [], 5))
    def test_span_union(self):
        chunks = [{'relative_path':'a','start_line':1,'end_line':3}, {'relative_path':'a','start_line':2,'end_line':4}]
        m = b.span_coverage(chunks,[{'file':'a','start':1,'end':5}])
        self.assertEqual(m['mean_line_coverage'], .8)
        self.assertEqual(m['fully_covered_span_fraction'], 0)
    def test_bad_path(self):
        with self.assertRaises(ValueError): b.file_path({'relative_path':'../a'})
    def test_dataset(self):
        data = b.validate_dataset(json.loads(b.DEFAULT_QUESTIONS.read_text(encoding='utf-8')))
        self.assertEqual(len(data['questions']),15)
        self.assertEqual(sum(q['answerable'] for q in data['questions']),12)

if __name__ == '__main__': unittest.main()
