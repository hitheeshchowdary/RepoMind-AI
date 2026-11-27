
import math


class RankFusionService:
    """
    Weighted Reciprocal Rank Fusion for combining
    dense, lexical and exact retrieval results.
    """

    DEFAULT_WEIGHTS = {
        "dense": 1.0,
        "lexical": 1.0,
        "exact": 2.0
    }

    def __init__(
        self,
        k: int = 60,
        weights: dict | None = None
    ):

        if k < 1:
            raise ValueError(
                "RRF constant must be positive."
            )

        self.k = k

        self.weights = dict(
            self.DEFAULT_WEIGHTS
            if weights is None
            else weights
        )

        for weight in self.weights.values():

            if (
                not math.isfinite(weight)
                or weight < 0
            ):
                raise ValueError(
                    "Weights must be finite "
                    "and non-negative."
                )

    @staticmethod
    def chunk_key(chunk: dict) -> tuple:

        file_path = chunk.get("file_path")
        chunk_index = chunk.get("chunk_index")

        if not file_path or chunk_index is None:
            raise ValueError(
                "Missing chunk identity metadata."
            )

        return (
            file_path.replace("\\", "/"),
            int(chunk_index)
        )

    def fuse(
        self,
        ranked_results: dict,
        repository_name: str,
        top_k: int = 10
    ) -> list[dict]:

        if not repository_name.strip():
            raise ValueError(
                "Repository name cannot be empty."
            )

        if not 1 <= top_k <= 100:
            raise ValueError(
                "top_k must be between 1 and 100."
            )

        fused = {}

        for method, results in ranked_results.items():

            if method not in self.weights:
                raise ValueError(
                    f"Unknown retrieval method: {method}"
                )

            weight = self.weights[method]

            if weight == 0:
                continue

            seen = set()
            rank = 0

            for chunk in results:

                chunk_repository = chunk.get(
                    "repository_name"
                )

                if chunk_repository != repository_name:
                    raise ValueError(
                        "Cross-repository or missing "
                        "repository metadata detected."
                    )

                key = self.chunk_key(chunk)

                if key in seen:
                    continue

                seen.add(key)
                rank += 1

                if key not in fused:

                    fused[key] = {
                        **chunk,
                        "rrf_score": 0.0,
                        "retrieval_methods": [],
                        "retrieval_ranks": {},
                        "retrieval_scores": {},
                        "matched_definitions": [],
                        "matched_references": [],
                        "filename_match": False
                    }

                item = fused[key]

                if item.get("content") != chunk.get("content"):
                    raise ValueError(
                        "Conflicting content for the "
                        "same chunk identity."
                    )

                existing_id = item.get("chunk_id")
                incoming_id = chunk.get("chunk_id")

                if (
                    existing_id
                    and incoming_id
                    and existing_id != incoming_id
                ):
                    raise ValueError(
                        "Conflicting chunk IDs."
                    )

                if incoming_id:
                    item["chunk_id"] = incoming_id

                contribution = (
                    weight / (self.k + rank)
                )

                item["rrf_score"] += contribution

                item["retrieval_methods"].append(
                    method
                )

                item["retrieval_ranks"][method] = rank

                if method == "dense":

                    distance = chunk.get("distance")

                    if distance is not None:

                        item["distance"] = distance

                        item["retrieval_scores"][
                            method
                        ] = distance

                elif method == "lexical":

                    item["retrieval_scores"][
                        method
                    ] = chunk.get("bm25_score")

                elif method == "exact":

                    item["retrieval_scores"][
                        method
                    ] = chunk.get("exact_score")

                for field in (
                    "matched_definitions",
                    "matched_references"
                ):

                    item[field] = list(
                        dict.fromkeys(
                            item[field]
                            + chunk.get(field, [])
                        )
                    )

                item["filename_match"] = (
                    item["filename_match"]
                    or chunk.get(
                        "filename_match",
                        False
                    )
                )

        results = list(fused.values())

        results.sort(
            key=lambda chunk: (
                -chunk["rrf_score"],
                -len(chunk["retrieval_methods"]),
                chunk["file_path"],
                chunk["chunk_index"]
            )
        )

        results = results[:top_k]

        for rank, chunk in enumerate(
            results,
            start=1
        ):

            chunk["fusion_rank"] = rank

            chunk["retrieval_method"] = "hybrid"

        return results
