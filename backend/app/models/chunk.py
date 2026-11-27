
from pydantic import BaseModel, Field, model_validator
from typing import Optional


class Chunk(BaseModel):
    """
    Represents a source code chunk with optional
    verified citation metadata.
    """

    chunk_id: str
    repository_name: str
    file_name: str
    file_path: str
    language: str
    chunk_index: int
    content: str

    relative_path: Optional[str] = None

    start_line: Optional[int] = Field(
        default=None,
        ge=1
    )

    end_line: Optional[int] = Field(
        default=None,
        ge=1
    )

    embedding: Optional[list[float]] = None

    @model_validator(mode="after")
    def validate_line_range(self):

        if (self.start_line is None) != (
            self.end_line is None
        ):
            raise ValueError(
                "Both line boundaries must be provided."
            )

        if self.start_line is not None:

            if self.end_line < self.start_line:
                raise ValueError(
                    "Invalid source line range."
                )

            expected_lines = (
                self.end_line - self.start_line + 1
            )

            actual_lines = len(
                self.content.split("\n")
            )

            if expected_lines != actual_lines:
                raise ValueError(
                    "Line range does not match chunk content."
                )

        return self
