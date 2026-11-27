
import hashlib

from app.models.chunk import Chunk
from app.embeddings.embedding_service import EmbeddingService


class ChunkService:
    """
    Splits repository files into overlapping chunks
    while preserving original source line positions.
    """

    def __init__(self):
        self.embedding_service = EmbeddingService()

    def chunk_text(
        self,
        repository_name: str,
        file_name: str,
        file_path: str,
        language: str,
        text: str,
        chunk_size: int = 50,
        overlap: int = 10,
        relative_path: str | None = None,
    ) -> list[Chunk]:

        if chunk_size <= 0:
            raise ValueError(
                "Chunk size must be positive."
            )

        if not 0 <= overlap < chunk_size:
            raise ValueError(
                "Overlap must be smaller than chunk size."
            )

        if not text or not text.strip():
            return []

        normalized_text = (
            text.replace("\r\n", "\n")
                .replace("\r", "\n")
        )

        lines = normalized_text.split("\n")

        if lines[-1] == "":
            lines.pop()

        chunks = []
        start = 0
        window_index = 0

        while start < len(lines):

            end = min(
                start + chunk_size,
                len(lines)
            )

            chunk_content = "\n".join(
                lines[start:end]
            )

            if chunk_content.strip():

                embedding = (
                    self.embedding_service
                    .generate_embedding(chunk_content)
                )

                raw_id = (
                    f"{repository_name}:"
                    f"{file_path}:"
                    f"{window_index}"
                )

                chunk_id = hashlib.md5(
                    raw_id.encode("utf-8")
                ).hexdigest()

                chunks.append(
                    Chunk(
                        chunk_id=chunk_id,
                        repository_name=repository_name,
                        file_name=file_name,
                        file_path=file_path,
                        relative_path=relative_path,
                        language=language,
                        chunk_index=window_index,
                        content=chunk_content,
                        start_line=start + 1,
                        end_line=end,
                        embedding=embedding,
                    )
                )

            if end == len(lines):
                break

            start += chunk_size - overlap
            window_index += 1

        return chunks
