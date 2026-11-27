
import hashlib
import json
import threading

from app.vectorstore.chroma_service import ChromaService
from app.services.lexical_search_service import LexicalSearchService


class IndexSyncService:
    """
    Synchronizes the derived SQLite lexical index
    with authoritative ChromaDB repository chunks.
    """

    _lock = threading.RLock()

    def __init__(
        self,
        dense_service=None,
        lexical_service=None
    ):

        self.dense_service = (
            dense_service or ChromaService()
        )

        self.lexical_service = (
            lexical_service or LexicalSearchService()
        )

    @staticmethod
    def fingerprint(chunks: list[dict]) -> str:

        digest = hashlib.sha256()

        for chunk in sorted(
            chunks,
            key=lambda item: item["chunk_id"]
        ):

            record = {
                field: chunk[field]
                for field in (
                    "chunk_id",
                    "repository_name",
                    "file_name",
                    "file_path",
                    "language",
                    "chunk_index",
                    "content"
                )
            }

            record.update({
                "relative_path": (
                    chunk.get("relative_path") or None
                ),
                "start_line": (
                    chunk.get("start_line") or None
                ),
                "end_line": (
                    chunk.get("end_line") or None
                )
            })

            encoded = json.dumps(
                record,
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":")
            ).encode("utf-8")

            digest.update(encoded)
            digest.update(b"\n")

        return digest.hexdigest()

    def get_dense_chunks(
        self,
        repository_name: str
    ) -> list[dict]:

        stored = self.dense_service.collection.get(
            where={
                "repository_name": repository_name
            },
            include=[
                "documents",
                "metadatas"
            ]
        )

        chunks = []

        for chunk_id, document, metadata in zip(
            stored["ids"],
            stored["documents"],
            stored["metadatas"],
            strict=True
        ):

            if metadata["repository_name"] != repository_name:
                raise RuntimeError(
                    "Repository identity mismatch."
                )

            if not document or not document.strip():
                continue

            chunks.append({
                "chunk_id": chunk_id,
                "repository_name": repository_name,
                "file_name": metadata["file_name"],
                "file_path": metadata["file_path"],
                "language": metadata["language"],
                "chunk_index": metadata["chunk_index"],
                "content": document,
                "relative_path": (
                    metadata.get("relative_path") or None
                ),
                "start_line": (
                    metadata.get("start_line") or None
                ),
                "end_line": (
                    metadata.get("end_line") or None
                )
            })

        return chunks

    def get_lexical_chunks(
        self,
        repository_name: str
    ) -> list[dict]:

        with self.lexical_service._connect() as connection:

            rows = connection.execute(
                """
                SELECT *
                FROM lexical_chunks
                WHERE repository_name = ?
                """,
                (repository_name,)
            ).fetchall()

        return [dict(row) for row in rows]

    def synchronize(
        self,
        repository_name: str
    ) -> dict:

        if not repository_name.strip():
            raise ValueError(
                "Repository name cannot be empty."
            )

        with self._lock:

            dense_chunks = self.get_dense_chunks(
                repository_name
            )

            lexical_chunks = self.get_lexical_chunks(
                repository_name
            )

            dense_hash = self.fingerprint(
                dense_chunks
            )

            lexical_hash = self.fingerprint(
                lexical_chunks
            )

            if dense_hash == lexical_hash:

                return {
                    "repository_name": repository_name,
                    "status": "unchanged",
                    "chunk_count": len(dense_chunks),
                    "fingerprint": dense_hash
                }

            indexed = self.lexical_service.replace_repository(
                repository_name,
                dense_chunks
            )

            verified_chunks = self.get_lexical_chunks(
                repository_name
            )

            if (
                indexed != len(dense_chunks)
                or self.fingerprint(verified_chunks)
                != dense_hash
            ):

                raise RuntimeError(
                    "Lexical synchronization verification failed."
                )

            return {
                "repository_name": repository_name,
                "status": "rebuilt",
                "chunk_count": indexed,
                "fingerprint": dense_hash
            }
