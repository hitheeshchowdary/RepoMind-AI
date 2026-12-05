import unittest
from unittest.mock import patch
from app.services.grounded_evidence import GroundedEvidence as G
from app.services.citation_service import CitationService
from app.llm.prompt_builder import PromptBuilder


def chunk(cid, start, content, repo="r", path="auth.py"):
    return {"chunk_id":cid,"repository_name":repo,"file_path":path,"file_name":path,"start_line":start,"end_line":start+len(content.split("\n"))-1,"content":content,"selection_rank":1}


class GroundedEvidenceTests(unittest.TestCase):
    def setUp(self):
        p = patch.dict("os.environ", {"GROUNDED_EVIDENCE_ENABLED":"true"})
        p.start(); self.addCleanup(p.stop)

    def test_complement(self):
        a=chunk("a",1,"def login(): pass")
        b=chunk("b",51,"def login_session(): return password")
        c=chunk("c",101,"def login(): pass",path="other.py")
        self.assertEqual([x["chunk_id"] for x in G.complement("How does login work?",[a],[a,b,c],"r","general")],["a","b"])

    def test_foreign(self):
        a=chunk("a",1,"def login(): pass")
        with self.assertRaises(RuntimeError):
            G.complement("login",[a],[chunk("b",51,"def login(): pass",repo="foreign")],"r","general")

    def test_flag_off(self):
        with patch.dict("os.environ", {"GROUNDED_EVIDENCE_ENABLED":"false"}):
            a=chunk("a",1,"def login(): pass")
            self.assertEqual(G.complement("login",[a],[],"r","general"),[a])
            self.assertEqual(G.extra_budget("architecture"),0)

    def test_declarations(self):
        a=chunk("a",41,"import sqlite3\ndef login():\n    pass")
        self.assertEqual(G.declarations(a),["Line 41: import sqlite3","Line 42: function declaration login"])

    def test_partial_syntax(self):
        self.assertEqual(G.declarations(chunk("a",1,"def login(")),[])

    def test_prompt_provenance(self):
        prompt=PromptBuilder().build_prompt("login",[chunk("a",41,"def login(): pass")])
        self.assertIn("Line 41: function declaration login",prompt)
        self.assertIn("[E1]",prompt)
        self.assertIn("exclusivity",prompt)

    def test_malformed(self):
        s=CitationService(); e=s.prepare_evidence([chunk("a",1,"def login(): pass")])
        self.assertEqual(s.validate_answer("Login [E1]. Broken [E2",e)["citation_status"],"invalid")
        self.assertEqual(s.validate_answer("Login [E1].",e)["citation_status"],"valid")

    def test_overlap(self):
        a=chunk("a",1,"def login(): pass\n# login\n# login")
        b=chunk("b",2,"# login\ndef login(): pass")
        self.assertEqual(G.complement("login",[a],[b],"r","general"),[a])
