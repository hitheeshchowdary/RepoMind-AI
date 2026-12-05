import unittest
from unittest.mock import patch
from app.agents.verifier_agent import EvidenceVerifier

class NormalizedVerifierTests(unittest.TestCase):
    def check(self, question, content, path="src/worker.py", qtype="general", repo="r"):
        with patch.dict("os.environ", {"NORMALIZED_VERIFIER_ENABLED":"true"}):
            return EvidenceVerifier().verify({"question":question,"question_type":qtype,"repository_name":"r","retrieved_chunks":[{"repository_name":repo,"content":content,"file_path":path,"file_name":path.split("/")[-1]}]})
    def test_plural_and_possessive(self):
        self.assertEqual(EvidenceVerifier.normalized_terms("user's passwords"), {"user","password"})
    def test_external_library_not_definition(self):
        self.assertEqual(self.check("How is FastAPI used?", "from fastapi import FastAPI\napp = FastAPI()")['verification_status'], "sufficient")
    def test_missing_acronym(self):
        self.assertEqual(self.check("How does OAuth exchange a login token?", "def exchange_login_token(): pass")['verification_status'], "insufficient")
    def test_foreign_evidence(self):
        self.assertEqual(self.check("How are passwords saved?", "password saved", repo="other")['retrieved_chunks'], [])
    def test_echo(self):
        self.assertEqual(self.check("How are passwords saved?", 'question = "How are passwords saved?"')['verification_status'], "insufficient")
    def test_planned(self):
        self.assertEqual(self.check("How is authentication handled?", "future work authentication handled", "README.md")['verification_status'], "insufficient")
    def test_flag_off(self):
        with patch.dict("os.environ", {"NORMALIZED_VERIFIER_ENABLED":"false"}):
            with patch.object(EvidenceVerifier,"verify_legacy",return_value={"legacy":True}):
                self.assertEqual(EvidenceVerifier().verify({}), {"legacy":True})
    def test_irrelevant_architecture(self):
        self.assertEqual(self.check("How does payment settlement architecture work?", "def resize_image(): pass", qtype="architecture")['verification_status'], "insufficient")
