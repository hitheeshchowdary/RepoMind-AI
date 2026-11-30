import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from app.services.auth_service import AuthService, DuplicateEmailError


class TestAuthService(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'auth.sqlite3'
        self.service = AuthService(self.path)
        self.password = 'Synthetic password 123!'

    def register(self):
        return self.service.register('User@example.com', self.password)

    def session(self):
        return self.service.create_session(self.register()['user_id'])['token']

    def test_register(self):
        user = self.register()
        self.assertEqual(user['email'], 'user@example.com')
        self.assertNotIn('password_hash', user)
        self.assertNotIn('password', user)

    def test_duplicate_email(self):
        self.register()
        with self.assertRaises(DuplicateEmailError):
            self.service.register(' USER@example.com ', self.password)

    def test_invalid_email(self):
        for email in ('invalid', 'a..b@example.com', 'a@-example.com'):
            with self.subTest(email=email), self.assertRaises(ValueError):
                self.service.register(email, self.password)

    def test_password_limits(self):
        for password in ('short', 'x'*129):
            with self.assertRaises(ValueError):
                self.service.register('user@example.com', password)

    def test_password_hash(self):
        self.register()
        with closing(sqlite3.connect(self.path)) as db, db:
            encoded = db.execute('SELECT password_hash FROM users').fetchone()[0]
        self.assertTrue(encoded.startswith('$argon2id$'))
        self.assertNotIn(self.password, encoded)

    def test_valid_login(self):
        user = self.register()
        self.assertEqual(self.service.authenticate('USER@example.com', self.password), user)

    def test_wrong_password(self):
        self.register()
        self.assertIsNone(self.service.authenticate('user@example.com', 'Wrong password 123'))

    def test_unknown_user(self):
        self.assertIsNone(self.service.authenticate('unknown@example.com', self.password))

    def test_session_lookup(self):
        token = self.session()
        self.assertEqual(self.service.get_session_user(token)['email'], 'user@example.com')

    def test_token_stored_as_hash(self):
        token = self.session()
        with closing(sqlite3.connect(self.path)) as db, db:
            digest = db.execute('SELECT token_hash FROM sessions').fetchone()[0]
        self.assertEqual(digest, hashlib.sha256(token.encode()).hexdigest())
        self.assertNotEqual(digest, token)

    def test_expired_session(self):
        with patch('app.services.auth_service.time.time', return_value=1000):
            token = self.session()
        with patch('app.services.auth_service.time.time', return_value=1000 + self.service.SESSION_SECONDS):
            self.assertIsNone(self.service.get_session_user(token))

    def test_revoked_session(self):
        token = self.session()
        self.assertTrue(self.service.revoke_session(token))
        self.assertIsNone(self.service.get_session_user(token))
        self.assertFalse(self.service.revoke_session(token))

    def test_invalid_token(self):
        self.assertIsNone(self.service.get_session_user('invalid'))
        self.assertFalse(self.service.revoke_session(None))

    def test_unknown_user_cannot_create_session(self):
        with self.assertRaises(ValueError):
            self.service.create_session('unknown')

    def test_disabled_account(self):
        token = self.session()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE users SET is_active=0')
        self.assertIsNone(self.service.get_session_user(token))
        self.assertIsNone(self.service.authenticate('user@example.com', self.password))

    def test_session_persistence(self):
        token = self.session()
        self.assertIsNotNone(AuthService(self.path).get_session_user(token))

    def test_user_session_isolation(self):
        a = self.register()
        b = self.service.register('other@example.com', self.password)
        ta = self.service.create_session(a['user_id'])['token']
        tb = self.service.create_session(b['user_id'])['token']
        self.assertNotEqual(ta, tb)
        self.assertEqual(self.service.revoke_user_sessions(a['user_id']), 1)
        self.assertIsNone(self.service.get_session_user(ta))
        self.assertEqual(self.service.get_session_user(tb), b)


if __name__ == '__main__':
    unittest.main()
