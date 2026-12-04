import unittest
from app.services.evidence_quality_service import EvidenceQualityService as Q
from app.services.question_service import QuestionService


class RetrievalQualityTests(unittest.TestCase):
    def test_inventory_classification(self):
        service = QuestionService()
        self.assertEqual(service.classify_question("What tests are already available in this project?"), "test_inventory")
        self.assertEqual(service.classify_question("How is the Python code organized across the repository?"), "python_inventory")
        self.assertNotEqual(service.classify_question("How does test_login.py work?"), "test_inventory")
        self.assertIsNone(Q.inventory_intent("What tests cover authentication?"))

    def test_artifacts(self):
        self.assertTrue(Q.artifact({"relative_path": "backend/data/repositories.json"}))
        self.assertTrue(Q.artifact({"relative_path": "evaluation/evaluation_results.json"}))
        self.assertFalse(Q.artifact({"relative_path": "data/catalog.json"}))
        self.assertFalse(Q.artifact({"relative_path": "evaluation/score.py"}))

    def test_echo_and_implementation(self):
        question = "How does the API layer work in this project?"
        echo = {"relative_path": "ui/Workspace.jsx", "content": 'label = "How does the API layer work in this project?"'}
        route = {"relative_path": "server/routes.py", "content": '@router.get("/items")\ndef list_items(): pass'}
        self.assertTrue(Q.echo(question, echo))
        self.assertEqual(Q.implementation_score("api", echo), 0)
        self.assertGreater(Q.implementation_score("api", route), 0.38)

    def test_inventory(self):
        files = [{"relative_path": "tests/test_auth.py"}, {"relative_path": "tests/test_auth.py"}, {"relative_path": "src/main.py"}, {"relative_path": "../test_secret.py"}]
        answer = Q.inventory(files, "test_inventory")
        self.assertIn("Found 1", answer)
        self.assertIn("test_auth.py", answer)
        self.assertNotIn("test_secret", answer)
        self.assertIn("Found 2", Q.inventory(files, "python_inventory"))

    def test_persisted_metadata_inventory(self):
        repo = "repo_" + "a" * 32
        prefix = f"uploads/extracted/{repo}/"
        files = [
            {"name": "test_auth.py", "path": prefix + "backend/tests/test_auth.py", "extension": ".py", "language": "Python", "size_kb": 1},
            {"name": "main.py", "path": (prefix + "backend/app/main.py").replace("/", "\\")},
            {"name": "test.py", "path": prefix + "backend/test.py"},
            {"relative_path": "backend/tests/test_auth.py"},
            {"path": "uploads/extracted/repo_" + "b" * 32 + "/test_foreign.py"},
            {"path": prefix + "../test_escape.py"},
            {"path": "C:/private/test_secret.py"},
        ]
        answer = Q.inventory(files, "test_inventory", repository_name=repo)
        self.assertIn("Found 2", answer)
        self.assertIn("backend/tests", answer)
        for forbidden in ("uploads/extracted", "test_foreign", "test_escape", "test_secret"):
            self.assertNotIn(forbidden, answer)
        self.assertIn("Found 3", Q.inventory(files, "python_inventory", repository_name=repo))

    def test_metadata_inventory_counts(self):
        repo = "repo_" + "c" * 32
        prefix = f"uploads/extracted/{repo}/"
        names = [f"backend/tests/test_case_{i}.py" for i in range(25)]
        names += ["backend/test.py"]
        names += [f"backend/app/module_{i}.py" for i in range(60)]
        files = [{"name": n.split("/")[-1], "path": prefix + n, "extension": ".py", "language": "Python", "size_kb": 1} for n in names]
        self.assertIn("Found 26", Q.inventory(files, "test_inventory", repository_name=repo))
        self.assertIn("Found 86", Q.inventory(files, "python_inventory", repository_name=repo))
