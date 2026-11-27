
import sqlite3
import time

from contextlib import contextmanager
from pathlib import Path

from app.services.code_tokenizer import CodeTokenizer


class LexicalSearchService:
    """
    Persistent lexical retrieval using SQLite FTS5
    and BM25 ranking.

    ChromaDB remains the primary chunk store.
    SQLite acts as a derived lexical search index.
    """

    DEFAULT_DATABASE = (
        Path(__file__).resolve().parents[2]
        / "data"
        / "lexical_index.sqlite3"
    )

    def __init__(self, database_path=None):

        self.database_path = Path(
            database_path or self.DEFAULT_DATABASE
        )

        self.database_path.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        self._initialize_database()

    @contextmanager
    def _connect(self):

        connection = sqlite3.connect(
            str(self.database_path),
            timeout=10
        )

        connection.row_factory = sqlite3.Row

        try:
            yield connection
            connection.commit()

        except Exception:
            connection.rollback()
            raise

        finally:
            connection.close()

    def _initialize_database(self):

        with self._connect() as connection:

            connection.execute("""
                CREATE TABLE IF NOT EXISTS lexical_chunks (
                    chunk_id TEXT PRIMARY KEY,
                    repository_name TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    language TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    relative_path TEXT,
                    start_line INTEGER,
                    end_line INTEGER
                )
            """)

            existing_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(lexical_chunks)"
                ).fetchall()
            }

            citation_columns = {
                "relative_path": "TEXT",
                "start_line": "INTEGER",
                "end_line": "INTEGER"
            }

            for column, data_type in citation_columns.items():

                if column not in existing_columns:

                    connection.execute(
                        f"ALTER TABLE lexical_chunks "
                        f"ADD COLUMN {column} {data_type}"
                    )

            connection.execute("""
                CREATE INDEX IF NOT EXISTS
                idx_lexical_repository
                ON lexical_chunks(repository_name)
            """)

            connection.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS
                lexical_fts USING fts5(
                    chunk_id UNINDEXED,
                    repository_name UNINDEXED,
                    file_tokens,
                    content_tokens,
                    tokenize='unicode61 tokenchars ''_'''
                )
            """)

    def replace_repository(
        self,
        repository_name: str,
        chunks: list[dict]
    ) -> int:
        """
        Replace one repository's lexical index
        inside a single SQLite transaction.
        """

        if not repository_name.strip():
            raise ValueError(
                "Repository name cannot be empty."
            )

        start_time = time.perf_counter()

        records = []
        fts_records = []
        seen_ids = set()

        for chunk in chunks:

            chunk_id = chunk["chunk_id"]
            content = chunk["content"]

            if chunk.get("repository_name") != repository_name:
                raise ValueError(
                    "Chunk repository mismatch."
                )

            if chunk_id in seen_ids:
                raise ValueError(
                    f"Duplicate chunk ID: {chunk_id}"
                )

            seen_ids.add(chunk_id)

            if not content or not content.strip():
                continue

            file_name = chunk.get("file_name", "")
            file_path = chunk.get("file_path", "")
            language = chunk.get("language", "")
            chunk_index = chunk.get("chunk_index", 0)

            records.append((
                chunk_id,
                repository_name,
                file_name,
                file_path,
                language,
                chunk_index,
                content,
                chunk.get("relative_path") or None,
                chunk.get("start_line") or None,
                chunk.get("end_line") or None
            ))

            file_tokens = CodeTokenizer.normalize_document(
                f"{file_name} {file_path}"
            )

            content_tokens = CodeTokenizer.normalize_document(
                content
            )

            fts_records.append((
                chunk_id,
                repository_name,
                file_tokens,
                content_tokens
            ))

        with self._connect() as connection:

            connection.execute("BEGIN IMMEDIATE")

            connection.execute("""
                DELETE FROM lexical_fts
                WHERE repository_name = ?
            """, (repository_name,))

            connection.execute("""
                DELETE FROM lexical_chunks
                WHERE repository_name = ?
            """, (repository_name,))

            connection.executemany("""
                INSERT INTO lexical_chunks (
                    chunk_id,
                    repository_name,
                    file_name,
                    file_path,
                    language,
                    chunk_index,
                    content,
                    relative_path,
                    start_line,
                    end_line
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, records)

            connection.executemany("""
                INSERT INTO lexical_fts (
                    chunk_id,
                    repository_name,
                    file_tokens,
                    content_tokens
                )
                VALUES (?, ?, ?, ?)
            """, fts_records)

        elapsed = time.perf_counter() - start_time

        print(
            f"[LexicalSearch] Indexed {len(records)} "
            f"chunks for {repository_name} "
            f"in {elapsed:.3f}s"
        )

        return len(records)

    def search(
        self,
        repository_name: str,
        query: str,
        top_k: int = 10,
        file_name: str | None = None
    ) -> list[dict]:

        if not repository_name.strip():
            raise ValueError(
                "Repository name cannot be empty."
            )

        if not 1 <= top_k <= 100:
            raise ValueError(
                "top_k must be between 1 and 100."
            )

        fts_query = CodeTokenizer.build_fts_query(
            query
        )

        if not fts_query:
            return []

        start_time = time.perf_counter()

        sql = """
            SELECT
                c.chunk_id,
                c.repository_name,
                c.file_name,
                c.file_path,
                c.language,
                c.chunk_index,
                c.content,
                c.relative_path,
                c.start_line,
                c.end_line,
                bm25(
                    lexical_fts,
                    0.0,
                    0.0,
                    3.0,
                    1.0
                ) AS bm25_score
            FROM lexical_fts
            JOIN lexical_chunks AS c
                ON lexical_fts.chunk_id = c.chunk_id
            WHERE lexical_fts MATCH ?
                AND lexical_fts.repository_name = ?
                AND c.repository_name = ?
        """

        parameters = [
            fts_query,
            repository_name,
            repository_name
        ]

        if file_name:

            sql += """
                AND c.file_name = ? COLLATE NOCASE
            """

            parameters.append(file_name)

        sql += """
            ORDER BY bm25_score ASC, c.chunk_id ASC
            LIMIT ?
        """

        parameters.append(top_k)

        with self._connect() as connection:

            rows = connection.execute(
                sql,
                parameters
            ).fetchall()

        results = []

        for rank, row in enumerate(rows, start=1):

            chunk = dict(row)

            chunk["lexical_rank"] = rank
            chunk["retrieval_method"] = "lexical"

            results.append(chunk)

        elapsed = time.perf_counter() - start_time

        print(
            f"[LexicalSearch] Retrieved {len(results)} "
            f"chunks in {elapsed:.3f}s"
        )

        return results

    def count_chunks(
        self,
        repository_name: str
    ) -> int:

        with self._connect() as connection:

            row = connection.execute("""
                SELECT COUNT(*)
                FROM lexical_chunks
                WHERE repository_name = ?
            """, (repository_name,)).fetchone()

        return int(row[0])

    def delete_repository(
        self,
        repository_name: str
    ):

        if not repository_name.strip():
            raise ValueError(
                "Repository name cannot be empty."
            )

        with self._connect() as connection:

            connection.execute("BEGIN IMMEDIATE")

            connection.execute("""
                DELETE FROM lexical_fts
                WHERE repository_name = ?
            """, (repository_name,))

            connection.execute("""
                DELETE FROM lexical_chunks
                WHERE repository_name = ?
            """, (repository_name,))
