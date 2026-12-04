import logging
import math
import os
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)


class LocalReranker:
    """Optional, bounded local second-stage ranking. Never changes source text."""

    MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    MAX_CANDIDATES = 48
    _lock = threading.Lock()
    _model = None
    _failed = False

    @staticmethod
    def enabled():
        return os.getenv("RERANK_ENABLED", "false").strip().lower() == "true"

    @classmethod
    def _load(cls):
        if cls._model is None:
            from sentence_transformers import CrossEncoder
            cls._model = CrossEncoder(
                cls.MODEL, device="cpu", max_length=512,
                local_files_only=True, trust_remote_code=False,
                model_kwargs={"use_safetensors": True},
            )
        return cls._model

    @staticmethod
    def passage(chunk):
        path = str(chunk.get("relative_path") or chunk.get("file_name") or "")
        return "File: " + path[:500] + "\n" + str(chunk.get("content", ""))[:8000]

    @classmethod
    def rerank(cls, question, scored):
        if not cls.enabled() or len(scored) < 2:
            return scored
        # Input is already filtered and scored by the existing selector.
        # Limit the learned ranker to the best heuristic candidates.
        pool = scored[:cls.MAX_CANDIDATES]
        started = time.perf_counter()
        with cls._lock:
            if cls._failed:
                return scored
            try:
                model = cls._load()
                values = [float(x) for x in model.predict(
                    [(question, cls.passage(c)) for c in pool],
                    batch_size=8, show_progress_bar=False,
                )]
                if len(values) != len(pool) or not all(math.isfinite(v) for v in values):
                    raise ValueError("Invalid reranking scores")
            except Exception as exc:
                cls._failed = True
                logger.warning("Local reranker disabled until restart (%s); using existing ranking", type(exc).__name__)
                return scored
        # Fuse relative ranks, not incompatible raw relevance scores.
        # Equal learned scores share a rank; no artificial tie advantage.
        ordered = sorted(set(values), reverse=True)
        ranks = {v: i for i, v in enumerate(ordered)}
        result = []
        for i, (chunk, value) in enumerate(zip(pool, values)):
            original = 1.0 - i / (len(pool) - 1)
            learned = 1.0 - ranks[value] / max(1, len(ordered) - 1)
            fused = 0.40 * original + 0.60 * learned
            result.append({**chunk, "selection_score": fused,
                           "pre_rerank_score": chunk["selection_score"]})
        result.sort(key=lambda c: -c["selection_score"])
        # Keep the candidate pool bounded; no mixing score scales outside it.
        print(f"[LocalReranker] Candidates: {len(pool)} | Time: {time.perf_counter() - started:.3f}s")
        return result
