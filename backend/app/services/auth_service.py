"""Local account and revocable session storage. No repository access is granted here."""
import hashlib
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError
from argon2.low_level import Type


class DuplicateEmailError(ValueError):
    pass


class AuthService:
    SESSION_SECONDS = 24 * 60 * 60
    _hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4, type=Type.ID)
    _dummy_hash = None

    def __init__(self, storage_path=None):
        self.storage_path = Path(storage_path) if storage_path is not None else (
            Path(__file__).resolve().parents[2] / 'data' / 'auth.sqlite3'
        )
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1))
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
                CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at);
            ''')

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.storage_path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys = ON')
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _email(email):
        if not isinstance(email, str):
            raise ValueError('Invalid email address.')
        email = email.strip().lower()
        if len(email) > 254 or not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+", email):
            raise ValueError('Invalid email address.')
        local, domain = email.split('@')
        if len(local) > 64 or local.startswith('.') or local.endswith('.') or '..' in local or any(len(x)>63 or x.startswith('-') or x.endswith('-') for x in domain.split('.')):
            raise ValueError('Invalid email address.')
        return email

    @staticmethod
    def _password(password):
        if not isinstance(password, str) or not 12 <= len(password) <= 128:
            raise ValueError('Password must contain 12 to 128 characters.')
        try:
            password.encode('utf-8')
        except UnicodeError as error:
            raise ValueError('Invalid password encoding.') from error
        return password

    @staticmethod
    def _public(row):
        return {key: row[key] for key in ('user_id', 'email', 'created_at')}

    @staticmethod
    def _token_hash(token):
        if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
            return None
        return hashlib.sha256(token.encode('ascii')).hexdigest()

    def register(self, email, password):
        email = self._email(email)
        password = self._password(password)
        user = {'user_id': str(uuid.uuid4()), 'email': email, 'created_at': int(time.time())}
        encoded = self._hasher.hash(password)
        try:
            with self._connect() as db:
                db.execute('INSERT INTO users(user_id,email,password_hash,created_at) VALUES(?,?,?,?)',
                           (user['user_id'], email, encoded, user['created_at']))
        except sqlite3.IntegrityError as error:
            raise DuplicateEmailError('Unable to register this email.') from error
        return user

    def authenticate(self, email, password):
        try:
            email = self._email(email)
            password = self._password(password)
        except ValueError:
            return None
        with self._connect() as db:
            row = db.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone()
        if row is None:
            if AuthService._dummy_hash is None:
                AuthService._dummy_hash = self._hasher.hash(secrets.token_urlsafe(32))
            encoded = AuthService._dummy_hash
        else:
            encoded = row['password_hash']
        try:
            valid = self._hasher.verify(encoded, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return None
        if not valid or row is None or not row['is_active']:
            return None
        if self._hasher.check_needs_rehash(encoded):
            updated = self._hasher.hash(password)
            with self._connect() as db:
                db.execute('UPDATE users SET password_hash=? WHERE user_id=? AND password_hash=?',
                           (updated, row['user_id'], encoded))
        return self._public(row)

    def create_session(self, user_id):
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        expires = now + self.SESSION_SECONDS
        with self._connect() as db:
            db.execute('DELETE FROM sessions WHERE expires_at <= ?', (now,))
            result = db.execute('''INSERT INTO sessions(token_hash,user_id,created_at,expires_at)
                SELECT ?,user_id,?,? FROM users WHERE user_id=? AND is_active=1''',
                (self._token_hash(token), now, expires, user_id))
            if result.rowcount != 1:
                raise ValueError('Account unavailable.')
        return {'token': token, 'expires_at': expires}

    def get_session_user(self, token):
        digest = self._token_hash(token)
        if digest is None:
            return None
        with self._connect() as db:
            row = db.execute('''SELECT u.user_id,u.email,u.created_at FROM sessions s
                JOIN users u ON u.user_id=s.user_id
                WHERE s.token_hash=? AND s.expires_at>? AND u.is_active=1''',
                (digest, int(time.time()))).fetchone()
        return self._public(row) if row is not None else None

    def revoke_session(self, token):
        digest = self._token_hash(token)
        if digest is None:
            return False
        with self._connect() as db:
            return db.execute('DELETE FROM sessions WHERE token_hash=?', (digest,)).rowcount == 1

    def revoke_user_sessions(self, user_id):
        with self._connect() as db:
            return db.execute('DELETE FROM sessions WHERE user_id=?', (user_id,)).rowcount
