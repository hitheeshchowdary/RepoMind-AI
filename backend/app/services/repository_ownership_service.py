"""Persistent repository ownership and lifecycle management."""

import json
import re
import sqlite3
import time
import uuid

from contextlib import contextmanager
from pathlib import Path

from app.services.auth_service import AuthService


class RepositoryOwnershipService:
    """
    Store repository ownership independently of repository content.

    This service does not modify source files, embeddings,
    lexical indexes, metadata or code scan results.
    """

    REPOSITORY_ID_PATTERN = re.compile(
        r"repo_[a-f0-9]{32}"
    )

    SOURCE_TYPES = frozenset({
        "zip",
        "github",
    })

    STATUSES = frozenset({
        "indexing",
        "ready",
        "failed",
        "deleting",
    })

    TRANSITIONS = {
        "indexing": {"ready", "failed"},
        "ready": {"deleting"},
        "failed": {"deleting"},
        "deleting": set(),
    }

    MAX_DISPLAY_NAME_LENGTH = 100

    PUBLIC_FIELDS = (
        "repository_id",
        "owner_id",
        "display_name",
        "source_type",
        "status",
        "created_at",
        "updated_at",
    )

    def __init__(self, auth_service=None):

        self.auth_service = (
            auth_service
            if auth_service is not None
            else AuthService()
        )

        self.database_path = Path(
            self.auth_service.storage_path
        )

        self._initialize_database()

    @contextmanager
    def _connect(self):

        connection = sqlite3.connect(
            self.database_path,
            timeout=10,
        )

        connection.row_factory = sqlite3.Row

        try:
            connection.execute(
                "PRAGMA foreign_keys = ON"
            )

            with connection:
                yield connection

        finally:
            connection.close()

    def _initialize_database(self):

        with self._connect() as connection:

            connection.executescript("""
                CREATE TABLE IF NOT EXISTS repository_ownership (
                    repository_id TEXT PRIMARY KEY,

                    owner_id TEXT NOT NULL
                        REFERENCES users(user_id)
                        ON DELETE RESTRICT,

                    display_name TEXT NOT NULL
                        CHECK(
                            length(display_name)
                            BETWEEN 1 AND 100
                        ),

                    source_type TEXT NOT NULL
                        CHECK(
                            source_type IN ('zip', 'github')
                        ),

                    status TEXT NOT NULL
                        CHECK(
                            status IN (
                                'indexing',
                                'ready',
                                'failed',
                                'deleting'
                            )
                        ),

                    created_at INTEGER NOT NULL,

                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS repository_chat_turns (
                    turn_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    repository_id TEXT NOT NULL REFERENCES repository_ownership(repository_id) ON DELETE CASCADE,
                    question TEXT NOT NULL,
                    response_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_chat_repo_turn
                    ON repository_chat_turns(repository_id, turn_id);
                CREATE INDEX IF NOT EXISTS
                    idx_repository_ownership_owner
                ON repository_ownership(
                    owner_id,
                    status,
                    created_at
                );
            """)

    @classmethod
    def is_valid_repository_id(cls, repository_id):

        return (
            isinstance(repository_id, str)
            and cls.REPOSITORY_ID_PATTERN.fullmatch(
                repository_id
            ) is not None
        )

    @classmethod
    def _validate_display_name(cls, display_name):

        if not isinstance(display_name, str):
            raise ValueError(
                "Invalid repository display name."
            )

        display_name = display_name.strip()

        if (
            not display_name
            or len(display_name)
            > cls.MAX_DISPLAY_NAME_LENGTH
            or display_name in {".", ".."}
            or any(
                character in display_name
                for character in ("/", "\\", ":", "\x00")
            )
            or any(
                ord(character) < 32
                or ord(character) == 127
                for character in display_name
            )
        ):
            raise ValueError(
                "Invalid repository display name."
            )

        return display_name

    @classmethod
    def _public(cls, row):

        if row is None:
            return None

        return {
            field: row[field]
            for field in cls.PUBLIC_FIELDS
        }

    def create_repository(
        self,
        owner_id: str,
        display_name: str,
        source_type: str,
    ) -> dict:

        if not isinstance(owner_id, str) or not owner_id:
            raise ValueError("Invalid repository owner.")

        display_name = self._validate_display_name(
            display_name
        )

        if source_type not in self.SOURCE_TYPES:
            raise ValueError(
                "Invalid repository source type."
            )

        repository_id = f"repo_{uuid.uuid4().hex}"
        now = int(time.time())

        with self._connect() as connection:

            result = connection.execute("""
                INSERT INTO repository_ownership (
                    repository_id,
                    owner_id,
                    display_name,
                    source_type,
                    status,
                    created_at,
                    updated_at
                )
                SELECT
                    ?,
                    user_id,
                    ?,
                    ?,
                    'indexing',
                    ?,
                    ?
                FROM users
                WHERE user_id = ?
                    AND is_active = 1
            """, (
                repository_id,
                display_name,
                source_type,
                now,
                now,
                owner_id,
            ))

            if result.rowcount != 1:
                raise ValueError(
                    "Repository owner is unavailable."
                )

            row = connection.execute("""
                SELECT *
                FROM repository_ownership
                WHERE repository_id = ?
                    AND owner_id = ?
            """, (
                repository_id,
                owner_id,
            )).fetchone()

        return self._public(row)

    def get_repository(
        self,
        owner_id: str,
        repository_id: str,
        *,
        ready_only: bool = True,
    ) -> dict | None:

        if not self.is_valid_repository_id(
            repository_id
        ):
            return None

        sql = """
            SELECT r.*
            FROM repository_ownership AS r
            JOIN users AS u
                ON u.user_id = r.owner_id
            WHERE r.repository_id = ?
                AND r.owner_id = ?
                AND u.is_active = 1
        """

        if ready_only:
            sql += " AND r.status = 'ready'"

        with self._connect() as connection:

            row = connection.execute(
                sql,
                (repository_id, owner_id),
            ).fetchone()

        return self._public(row)

    def list_repositories(
        self,
        owner_id: str,
        *,
        ready_only: bool = True,
    ) -> list[dict]:

        sql = """
            SELECT r.*
            FROM repository_ownership AS r
            JOIN users AS u
                ON u.user_id = r.owner_id
            WHERE r.owner_id = ?
                AND u.is_active = 1
        """

        if ready_only:
            sql += " AND r.status = 'ready'"

        sql += """
            ORDER BY r.created_at DESC,
                     r.repository_id DESC
        """

        with self._connect() as connection:

            rows = connection.execute(
                sql,
                (owner_id,),
            ).fetchall()

        return [
            self._public(row)
            for row in rows
        ]

    def transition_status(
        self,
        owner_id: str,
        repository_id: str,
        expected_status: str,
        new_status: str,
    ) -> bool:

        if not self.is_valid_repository_id(
            repository_id
        ):
            return False

        if (
            expected_status not in self.STATUSES
            or new_status not in self.TRANSITIONS[
                expected_status
            ]
        ):
            raise ValueError(
                "Invalid repository status transition."
            )

        with self._connect() as connection:

            result = connection.execute("""
                UPDATE repository_ownership
                SET status = ?,
                    updated_at = ?
                WHERE repository_id = ?
                    AND owner_id = ?
                    AND status = ?
                    AND EXISTS (
                        SELECT 1
                        FROM users
                        WHERE user_id = ?
                            AND is_active = 1
                    )
            """, (
                new_status,
                int(time.time()),
                repository_id,
                owner_id,
                expected_status,
                owner_id,
            ))

            return result.rowcount == 1

    def delete_record(
        self,
        owner_id: str,
        repository_id: str,
    ) -> bool:
        """
        Remove the ownership record only after the caller
        has successfully completed repository cleanup.
        """

        if not self.is_valid_repository_id(
            repository_id
        ):
            return False

        with self._connect() as connection:

            result = connection.execute("""
                DELETE FROM repository_ownership
                WHERE repository_id = ?
                    AND owner_id = ?
                    AND status = 'deleting'
                    AND EXISTS (
                        SELECT 1
                        FROM users
                        WHERE user_id = ?
                            AND is_active = 1
                    )
            """, (
                repository_id,
                owner_id,
                owner_id,
            ))

            return result.rowcount == 1

    MAX_CHAT_TURNS = 50
    MAX_CHAT_RESPONSE_BYTES = 128 * 1024

    def _require_chat_owner(self, connection, owner_id, repository_id):
        row = connection.execute("""
            SELECT 1 FROM repository_ownership r JOIN users u ON u.user_id = r.owner_id
            WHERE r.repository_id = ? AND r.owner_id = ? AND r.status = 'ready' AND u.is_active = 1
        """, (repository_id, owner_id)).fetchone()
        if row is None:
            raise LookupError("Repository not found.")

    def save_chat_turn(self, owner_id, repository_id, question, response):
        payload = json.dumps(response, ensure_ascii=False, allow_nan=False)
        if len(payload.encode("utf-8")) > self.MAX_CHAT_RESPONSE_BYTES:
            raise ValueError("Chat response exceeds storage limit.")
        if not isinstance(question, str) or not 1 <= len(question) <= 2000:
            raise ValueError("Invalid chat question.")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._require_chat_owner(connection, owner_id, repository_id)
            connection.execute("INSERT INTO repository_chat_turns(repository_id, question, response_json) VALUES (?, ?, ?)", (repository_id, question, payload))
            connection.execute("""
                DELETE FROM repository_chat_turns WHERE repository_id = ? AND turn_id NOT IN (
                    SELECT turn_id FROM repository_chat_turns WHERE repository_id = ? ORDER BY turn_id DESC LIMIT ?
                )
            """, (repository_id, repository_id, self.MAX_CHAT_TURNS))

    def get_chat_history(self, owner_id, repository_id):
        with self._connect() as connection:
            connection.execute("BEGIN")
            self._require_chat_owner(connection, owner_id, repository_id)
            rows = connection.execute("SELECT turn_id, question, response_json FROM repository_chat_turns WHERE repository_id = ? ORDER BY turn_id", (repository_id,)).fetchall()
            return [{"turn_id": row["turn_id"], "question": row["question"], **json.loads(row["response_json"])} for row in rows]

    def clear_chat_history(self, owner_id, repository_id):
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._require_chat_owner(connection, owner_id, repository_id)
            connection.execute("DELETE FROM repository_chat_turns WHERE repository_id = ?", (repository_id,))
