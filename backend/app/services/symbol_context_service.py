
import ast

from app.services.exact_search_service import ExactSearchService


class SymbolContextService:
    """
    Expand exact Python symbol matches using indexed
    source lines and AST-defined symbol boundaries.

    Never imports or executes repository code.
    """

    MAX_FILE_LINES = 20000
    MAX_SYMBOL_CHUNKS = 8
    MAX_TARGET_FILES = 3

    def __init__(self, collection):
        self.collection = collection

    @staticmethod
    def reconstruct_source(chunks):

        lines = {}

        for chunk in chunks:

            start = chunk.get("start_line")
            end = chunk.get("end_line")
            content = chunk.get("content", "")

            if type(start) is not int or type(end) is not int:
                return None

            parts = content.split("\n")

            if start < 1 or end - start + 1 != len(parts):
                return None

            if end > SymbolContextService.MAX_FILE_LINES:
                return None

            for number, line in enumerate(parts, start):

                if number in lines and lines[number] != line:
                    return None

                lines[number] = line

        if not lines:
            return None

        # Missing blank-only windows are represented as
        # blank lines. Boundary coverage is checked later.
        source = "\n".join(
            lines.get(number, "")
            for number in range(1, max(lines) + 1)
        )

        return source, lines

    def get_file_chunks(self, repository_name, file_path):

        result = self.collection.get(
            where={
                "$and": [
                    {"repository_name": repository_name},
                    {"file_path": file_path}
                ]
            },
            include=["documents", "metadatas"]
        )

        chunks = []

        for chunk_id, content, metadata in zip(
            result["ids"],
            result["documents"],
            result["metadatas"],
            strict=True
        ):

            if metadata["repository_name"] != repository_name:
                continue

            if metadata["file_path"] != file_path:
                continue

            chunks.append({
                **metadata,
                "chunk_id": chunk_id,
                "content": content,
                "retrieval_method": "symbol_context"
            })

        return sorted(
            chunks,
            key=lambda chunk: chunk["chunk_index"]
        )

    def expand(self, repository_name, question, selected):

        symbols = ExactSearchService.extract_targets(
            question
        )["symbols"]

        if not symbols:
            return selected

        anchors = {}

        for chunk in selected:

            if chunk.get("repository_name") != repository_name:
                continue

            path = chunk.get("file_path", "")

            if not path.lower().endswith(".py"):
                continue

            for symbol in symbols:

                if ExactSearchService.definition_matches(
                    chunk.get("content", ""),
                    symbol
                ):
                    anchors.setdefault(path, set()).add(symbol)

        if not anchors:
            return selected

        expanded = {}

        for path, targets in list(anchors.items())[
            :self.MAX_TARGET_FILES
        ]:

            chunks = self.get_file_chunks(
                repository_name,
                path
            )

            reconstructed = self.reconstruct_source(chunks)

            if reconstructed is None:
                continue

            source, indexed_lines = reconstructed

            try:
                tree = ast.parse(source)

            except (SyntaxError, ValueError, RecursionError):
                continue

            for node in ast.walk(tree):

                if not isinstance(
                    node,
                    (
                        ast.FunctionDef,
                        ast.AsyncFunctionDef,
                        ast.ClassDef
                    )
                ):
                    continue

                if node.name not in targets:
                    continue

                start = node.lineno
                end = node.end_lineno

                if not end:
                    continue

                # Do not claim complete coverage when
                # source lines are missing from the index.
                if any(
                    line not in indexed_lines
                    for line in range(start, end + 1)
                ):
                    continue

                matching = [
                    chunk for chunk in chunks
                    if chunk.get("start_line", 0) <= end
                    and chunk.get("end_line", 0) >= start
                ]

                if len(matching) > self.MAX_SYMBOL_CHUNKS:
                    continue

                for chunk in matching:

                    chunk_id = chunk["chunk_id"]

                    if chunk_id not in expanded:

                        expanded[chunk_id] = {
                            **chunk,
                            "symbol_context_targets": [],
                            "rrf_score": 0.0
                        }

                    targets_found = expanded[chunk_id][
                        "symbol_context_targets"
                    ]

                    if node.name not in targets_found:
                        targets_found.append(node.name)

        if not expanded:
            return selected

        original = {
            chunk["chunk_id"]: chunk
            for chunk in selected
        }

        result = []

        for chunk_id, context in expanded.items():

            result.append({
                **original.get(chunk_id, {}),
                **context
            })

        for chunk in selected:

            if chunk["chunk_id"] not in expanded:
                result.append(chunk)

        for rank, chunk in enumerate(result, start=1):
            chunk["selection_rank"] = rank

        print(
            "[SymbolContext] Expanded chunks:",
            len(expanded),
            "| Total evidence:",
            len(result)
        )

        return result
