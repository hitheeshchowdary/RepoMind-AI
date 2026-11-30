
from pathlib import Path


class FileReaderService:
    """
    Read source files with a strict byte limit.
    """

    MAX_FILE_SIZE_BYTES = 2 * 1024 * 1024

    def read_file(
        self,
        file_path: Path,
    ) -> tuple[bool, str]:

        try:

            file_path = Path(file_path)

            if not file_path.is_file():
                return False, ""

            if (
                file_path.stat().st_size
                > self.MAX_FILE_SIZE_BYTES
            ):
                return False, ""

            with file_path.open("rb") as file:

                raw_content = file.read(
                    self.MAX_FILE_SIZE_BYTES + 1
                )

            if (
                len(raw_content)
                > self.MAX_FILE_SIZE_BYTES
            ):
                return False, ""

            content = raw_content.decode("utf-8")

            return True, content

        except (OSError, UnicodeError, ValueError):

            return False, ""
