
import time

import chromadb

from app.embeddings.embedding_service import EmbeddingService
from app.models.chunk import Chunk


class ChromaService:
    """
    Stores and retrieves repository chunks using ChromaDB.

    Supports:
    - Dense semantic retrieval
    - Repository-specific filtering
    - File-specific filtering
    - Repository-relative paths
    - Source line citation metadata
    - Backward compatibility with legacy chunks
    """

    def __init__(self):

        self.client = chromadb.PersistentClient(
            path="./chroma_db"
        )

        self.collection = self.client.get_or_create_collection(
            name="repository_chunks"
        )

        self.embedding_service = EmbeddingService()

    # =====================================================
    # STORE REPOSITORY CHUNKS
    # =====================================================

    def add_chunks(self, chunks: list[Chunk]):
        """
        Store multiple chunks in ChromaDB.
        """

        if not chunks:
            return

        ids = []
        documents = []
        embeddings = []
        metadatas = []

        for chunk in chunks:

            ids.append(chunk.chunk_id)

            documents.append(chunk.content)

            embeddings.append(chunk.embedding)

            metadatas.append(
                {
                    "repository_name": chunk.repository_name,
                    "file_name": chunk.file_name,
                    "file_path": chunk.file_path,
                    "language": chunk.language,
                    "chunk_index": chunk.chunk_index,

                    # Citation metadata

                    "relative_path": (
                        chunk.relative_path or ""
                    ),

                    "start_line": (
                        chunk.start_line or 0
                    ),

                    "end_line": (
                        chunk.end_line or 0
                    ),
                }
            )

        self.collection.add(
            ids=ids,
            documents=documents,
            embeddings=embeddings,
            metadatas=metadatas,
        )

    # =====================================================
    # SEARCH REPOSITORY CHUNKS
    # =====================================================

    def search_chunks(
        self,
        repository_name: str,
        query: str,
        top_k: int = 5,
        file_name: str | None = None,
    ):
        """
        Search for relevant repository chunks.

        If a filename is provided, retrieval is restricted
        to that specific file.
        """

        total_start = time.perf_counter()

        # -------------------------------------------------
        # Step 1: Generate query embedding
        # -------------------------------------------------

        embedding_start = time.perf_counter()

        query_embedding = (
            self.embedding_service.generate_embedding(
                query
            )
        )

        embedding_time = (
            time.perf_counter()
            - embedding_start
        )

        print(
            f"Query embedding: "
            f"{embedding_time:.2f} seconds"
        )

        # -------------------------------------------------
        # Step 2: Build ChromaDB filter
        # -------------------------------------------------

        if file_name:

            where_filter = {
                "$and": [
                    {
                        "repository_name": repository_name
                    },
                    {
                        "file_name": file_name
                    },
                ]
            }

            print(
                f"File-specific retrieval: "
                f"{file_name}"
            )

        else:

            where_filter = {
                "repository_name": repository_name
            }

        # -------------------------------------------------
        # Step 3: Search ChromaDB
        # -------------------------------------------------

        chroma_start = time.perf_counter()

        results = self.collection.query(
            query_embeddings=[query_embedding],
            n_results=top_k,
            where=where_filter,
        )

        chroma_time = (
            time.perf_counter()
            - chroma_start
        )

        print(
            f"ChromaDB query: "
            f"{chroma_time:.2f} seconds"
        )

        # -------------------------------------------------
        # Step 4: Extract query results
        # -------------------------------------------------

        documents = results.get(
            "documents",
            [[]],
        )[0]

        chunk_ids = results.get(
            "ids",
            [[]],
        )[0]

        metadatas = results.get(
            "metadatas",
            [[]],
        )[0]

        distances = results.get(
            "distances",
            [[]],
        )[0]

        retrieved_chunks = []

        # -------------------------------------------------
        # Step 5: Format retrieved chunks
        # -------------------------------------------------

        for chunk_id, document, metadata, distance in zip(
            chunk_ids,
            documents,
            metadatas,
            distances,
            strict=True,
        ):

            retrieved_chunks.append(
                {
                    "chunk_id": chunk_id,

                    "repository_name": (
                        metadata["repository_name"]
                    ),

                    "retrieval_method": "dense",

                    "content": document,

                    "file_name": metadata.get(
                        "file_name",
                        "Unknown",
                    ),

                    "file_path": metadata.get(
                        "file_path",
                        "",
                    ),

                    "language": metadata.get(
                        "language",
                        "",
                    ),

                    "chunk_index": metadata.get(
                        "chunk_index",
                        0,
                    ),

                    # Citation metadata
                    # Legacy values become None.

                    "relative_path": (
                        metadata.get("relative_path")
                        or None
                    ),

                    "start_line": (
                        metadata.get("start_line")
                        or None
                    ),

                    "end_line": (
                        metadata.get("end_line")
                        or None
                    ),

                    "distance": distance,
                }
            )

        # -------------------------------------------------
        # Step 6: Log retrieval time
        # -------------------------------------------------

        total_time = (
            time.perf_counter()
            - total_start
        )

        print(
            f"Total retrieval process: "
            f"{total_time:.2f} seconds"
        )

        return retrieved_chunks

    # =====================================================
    # DELETE ONE REPOSITORY'S CHUNKS
    # =====================================================

    def delete_repository_chunks(
        self,
        repository_name: str,
    ):
        """
        Delete chunks belonging to one repository.
        """

        self.collection.delete(
            where={
                "repository_name": repository_name
            }
        )

    # =====================================================
    # DELETE COLLECTION
    # =====================================================

    def delete_collection(self):
        """
        Delete the entire ChromaDB collection.
        """

        self.client.delete_collection(
            "repository_chunks"
        )

    # =====================================================
    # RESET COLLECTION
    # =====================================================

    def reset_collection(self):
        """
        Delete and recreate the ChromaDB collection.
        """

        try:

            self.client.delete_collection(
                "repository_chunks"
            )

        except Exception:
            pass

        self.collection = (
            self.client.get_or_create_collection(
                name="repository_chunks"
            )
        )
