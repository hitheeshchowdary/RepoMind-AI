import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.services.repository_ownership_service import RepositoryOwnershipService


class ChatHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "auth.sqlite3"
        connection = sqlite3.connect(self.path)
        try:
            connection.executescript("CREATE TABLE users(user_id TEXT PRIMARY KEY, is_active INTEGER); INSERT INTO users VALUES ('a',1),('b',1);")
        finally:
            connection.close()
        self.service = RepositoryOwnershipService(SimpleNamespace(storage_path=self.path))
        self.a = self.make_repo('a')
        self.b = self.make_repo('b')
        self.response = {"answer": "answer", "sources": [{"file": "a.py", "path": "a.py", "start_line": 1}]}

    def make_repo(self, owner):
        repo = self.service.create_repository(owner, 'test', 'zip')['repository_id']
        self.service.transition_status(owner, repo, 'indexing', 'ready')
        return repo

    def test_persistence_and_sources(self):
        self.service.save_chat_turn('a', self.a, 'question', self.response)
        reopened = RepositoryOwnershipService(SimpleNamespace(storage_path=self.path))
        turn = reopened.get_chat_history('a', self.a)[0]
        self.assertEqual(turn['question'], 'question')
        self.assertEqual(turn['sources'], self.response['sources'])
        self.assertEqual(turn['answer'], 'answer')

    def test_foreign_access(self):
        for action in [lambda: self.service.get_chat_history('b', self.a), lambda: self.service.clear_chat_history('b', self.a), lambda: self.service.save_chat_turn('b', self.a, 'x', self.response)]:
            with self.assertRaises(LookupError): action()

    def test_clear_isolated(self):
        self.service.save_chat_turn('a', self.a, 'a', self.response)
        self.service.save_chat_turn('b', self.b, 'b', self.response)
        self.service.clear_chat_history('a', self.a)
        self.assertEqual(self.service.get_chat_history('a', self.a), [])
        self.assertEqual(len(self.service.get_chat_history('b', self.b)), 1)

    def test_cascade(self):
        self.service.save_chat_turn('a', self.a, 'a', self.response)
        self.service.transition_status('a', self.a, 'ready', 'deleting')
        with self.assertRaises(LookupError): self.service.get_chat_history('a', self.a)
        self.assertTrue(self.service.delete_record('a', self.a))
        with self.service._connect() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM repository_chat_turns').fetchone()[0], 0)

    def test_retention(self):
        for i in range(55): self.service.save_chat_turn('a', self.a, str(i), self.response)
        turns = self.service.get_chat_history('a', self.a)
        self.assertEqual(len(turns), 50)
        self.assertEqual(turns[0]['question'], '5')
        self.assertEqual(turns[-1]['question'], '54')

    def test_oversize_rejected(self):
        with self.assertRaises(ValueError): self.service.save_chat_turn('a', self.a, 'q', {'answer': 'x' * 140000, 'sources': []})
        self.assertEqual(self.service.get_chat_history('a', self.a), [])
