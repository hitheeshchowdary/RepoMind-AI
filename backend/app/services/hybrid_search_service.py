
import logging
import time

from app.vectorstore.chroma_service import ChromaService
from app.services.lexical_search_service import LexicalSearchService
from app.services.exact_search_service import ExactSearchService
from app.services.rank_fusion_service import RankFusionService


logger = logging.getLogger(__name__)


class HybridSearchService:
    """
    Centralized hybrid repository retrieval.

    Combines:
    1. Dense semantic retrieval
    2. BM25 lexical retrieval
    3. Exact filename and symbol retrieval
    4. Weighted Reciprocal Rank Fusion
    """

    DENSE_CANDIDATES = 15
    LEXICAL_CANDIDATES = 15
    EXACT_CANDIDATES = 10

    def __init__(self):

        self.dense_service = ChromaService()

        self.lexical_service = LexicalSearchService()

        self.exact_service = ExactSearchService(
            database_path=self.lexical_service.database_path
        )

        self.fusion_service = RankFusionService(
            k=60,
            weights={
                "dense": 1.0,
                "lexical": 1.0,
                "exact": 2.0
            }
        )

    def _validate_candidates(
        self,
        repository_name: str,
        candidates: list[dict]
    ) -> list[dict]:

        if not candidates:
            return []

        ids = list(dict.fromkeys(
            chunk["chunk_id"]
            for chunk in candidates
            if chunk.get("chunk_id")
        ))

        if not ids:
            return []

        stored = self.dense_service.collection.get(
            ids=ids,
            where={
                "repository_name": repository_name
            },
            include=[
                "documents",
                "metadatas"
            ]
        )

        authoritative = {
            chunk_id: (document, metadata)
            for chunk_id, document, metadata in zip(
                stored["ids"],
                stored["documents"],
                stored["metadatas"],
                strict=True
            )
        }

        valid = []

        for chunk in candidates:

            chunk_id = chunk.get("chunk_id")

            if chunk_id not in authoritative:
                continue

            document, metadata = authoritative[chunk_id]

            if chunk.get("content") != document:
                continue

            if chunk.get("repository_name") != repository_name:
                continue

            fields = (
                "repository_name",
                "file_name",
                "file_path",
                "language",
                "chunk_index"
            )

            if any(
                chunk.get(field) != metadata.get(field)
                for field in fields
            ):
                continue

            citation_fields = (
                "relative_path",
                "start_line",
                "end_line"
            )

            if any(
                (chunk.get(field) or None)
                != (metadata.get(field) or None)
                for field in citation_fields
            ):
                continue

            valid.append(chunk)

        rejected = len(candidates) - len(valid)

        if rejected:

            logger.warning(
                "Rejected %s inconsistent retrieval candidates",
                rejected
            )

        return valid

    def search_chunks(
        self,
        repository_name: str,
        query: str,
        top_k: int = 10,
        file_name: str | None = None,
        semantic_query: str | None = None
    ) -> list[dict]:

        if not repository_name.strip():
            raise ValueError(
                "Repository name cannot be empty."
            )

        if not query.strip():
            return []

        if not 1 <= top_k <= 100:
            raise ValueError(
                "top_k must be between 1 and 100."
            )

        started = time.perf_counter()

        # Dense semantic retrieval

        dense_results = self.dense_service.search_chunks(
            repository_name=repository_name,
            query=semantic_query or query,
            top_k=max(
                top_k,
                self.DENSE_CANDIDATES
            ),
            file_name=file_name
        )

        # BM25 lexical retrieval

        lexical_results = self.lexical_service.search(
            repository_name=repository_name,
            query=query,
            top_k=max(
                top_k,
                self.LEXICAL_CANDIDATES
            ),
            file_name=file_name
        )

        # Exact filename and symbol retrieval

        exact_results = self.exact_service.search(
            repository_name=repository_name,
            query=query,
            top_k=max(
                top_k,
                self.EXACT_CANDIDATES
            ),
            file_name=file_name
        )

        # Reject stale lexical and exact evidence

        lexical_results = self._validate_candidates(
            repository_name,
            lexical_results
        )

        exact_results = self._validate_candidates(
            repository_name,
            exact_results
        )

        # Weighted Reciprocal Rank Fusion

        fused_results = self.fusion_service.fuse(
            ranked_results={
                "dense": dense_results,
                "lexical": lexical_results,
                "exact": exact_results
            },
            repository_name=repository_name,
            top_k=top_k
        )

        elapsed = (
            time.perf_counter() - started
        )

        print(
            "Hybrid retrieval | "
            f"Dense: {len(dense_results)} | "
            f"Lexical: {len(lexical_results)} | "
            f"Exact: {len(exact_results)} | "
            f"Fused: {len(fused_results)} | "
            f"Time: {elapsed:.4f}s"
        )

        return fused_results
