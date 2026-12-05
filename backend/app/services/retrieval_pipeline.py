
import time
import os
from app.services.hierarchical_evidence import HierarchicalEvidence
from app.services.grounded_evidence import GroundedEvidence
from app.services.local_reranker import LocalReranker
from app.services.adaptive_evidence import AdaptiveEvidence
from app.services.exact_search_service import ExactSearchService

from app.services.symbol_context_service import (
    SymbolContextService
)

from app.services.hybrid_search_service import (
    HybridSearchService
)

from app.services.index_sync_service import (
    IndexSyncService
)

from app.services.query_expansion_service import (
    QueryExpansionService
)

from app.services.evidence_selection_service import (
    EvidenceSelectionService
)


class RetrievalPipeline:

    @staticmethod
    def shared_recovery_enabled():
        return os.getenv("SHARED_RECOVERY_ENABLED", "false").strip().lower() == "true"

    def __init__(self):

        self.hybrid = HybridSearchService()

        self.synchronizer = IndexSyncService(
            dense_service=self.hybrid.dense_service,
            lexical_service=self.hybrid.lexical_service
        )

        self.expander = QueryExpansionService()

        self.selector = EvidenceSelectionService()

        self.symbol_context = SymbolContextService(
            self.hybrid.dense_service.collection
        )

    def search(
        self,
        repository_name: str,
        question: str,
        top_k: int = 10,
        question_type: str | None = None,
        file_name: str | None = None,
        synchronize: bool = True,
        expand: bool = True,
        additional_queries: list[str] | None = None
    ) -> list[dict]:

        if not repository_name.strip():
            raise ValueError(
                "Repository name cannot be empty."
            )

        if not question.strip():
            return []

        if not 1 <= top_k <= 100:
            raise ValueError(
                "top_k must be between 1 and 100."
            )

        started = time.perf_counter()

        # Ensure lexical evidence matches ChromaDB.

        if synchronize:

            sync_result = self.synchronizer.synchronize(
                repository_name
            )

            print(
                "[RetrievalPipeline] Index:",
                sync_result["status"],
                "| Chunks:",
                sync_result["chunk_count"]
            )

            if sync_result["chunk_count"] == 0:
                return []

        # Preserve explicit file scope.

        if file_name or not expand:

            queries = [question]

        else:

            queries = self.expander.expand(
                question=question,
                question_type=question_type
            )

        broad_question = question_type in {
            "architecture",
            "repository_overview"
        }

        if expand and not file_name and (len(queries) > 1 or (
                HierarchicalEvidence.enabled() and not any(ExactSearchService.extract_targets(question).values()))):
            planner_queries = [
                query.strip()
                for query in (additional_queries or [])
                if query and query.strip()
            ]

            queries = list(dict.fromkeys([
                *queries,
                *planner_queries[:4]
            ]))[:13]

        collected = {}

        candidate_limit = (
            max(top_k, 25)
            if broad_question and not file_name
            else max(top_k, 10)
        )

        targets = ExactSearchService.extract_targets(question)
        if (LocalReranker.enabled() and not file_name
                and not targets["filenames"] and not targets["symbols"]):
            candidate_limit = max(candidate_limit, 25)

        adaptive = (AdaptiveEvidence.enabled() and expand and not file_name
                    and not targets["filenames"] and not targets["symbols"])
        if adaptive:
            candidate_limit = max(candidate_limit, 25)
            queries = list(dict.fromkeys([*queries, *AdaptiveEvidence.focus_queries(question, queries)]))[:15]

        # Retrieve candidates for every query.

        def collect(search_queries):
            for query in search_queries:

                results = self.hybrid.search_chunks(
                    repository_name=repository_name,
                    query=query,
                    top_k=candidate_limit,
                    file_name=file_name
                )

                for chunk in results:

                    chunk_id = chunk["chunk_id"]

                    if (
                        chunk["repository_name"]
                        != repository_name
                    ):
                        raise RuntimeError(
                            "Repository evidence mismatch."
                        )

                    if file_name and (
                        chunk["file_name"] != file_name
                    ):
                        continue

                    previous = collected.get(chunk_id)

                    if previous is None:

                        collected[chunk_id] = chunk

                    elif (
                        chunk["rrf_score"]
                        > previous["rrf_score"]
                    ):

                        collected[chunk_id] = {**previous, **chunk}

        collect(queries)

        if HierarchicalEvidence.enabled() and expand and not file_name and not any(targets.values()):
            discovered = HierarchicalEvidence.discover(
                question, self.synchronizer.get_dense_chunks(repository_name), repository_name
            )
            # Do not invent RRF ranks for chunks discovered by the file layer.
            # Keep original hybrid scores, or zero for independently discovered chunks.
            for chunk in discovered:
                cid = chunk["chunk_id"]
                prior = collected.get(cid, {**chunk, "rrf_score": 0.0})
                collected[cid] = {**prior,
                                  "file_discovery_score": chunk["file_discovery_score"],
                                  "file_chunk_score": chunk["file_chunk_score"]}

        # Select final evidence.

        selected = self.selector.select(
            question=question,
            candidates=list(collected.values()),
            expanded_queries=queries,
            top_k=top_k
        )

        shared = self.shared_recovery_enabled() and expand and not file_name
        if adaptive or shared:
            followups = AdaptiveEvidence.dependency_queries(question, selected, queries) if adaptive else []
            initial = None
            if shared:
                # Local import avoids a module initialization cycle. Use the same verifier
                # as the final Fast/Agentic gate, without generating an answer.
                from app.agents.verifier_agent import EvidenceVerifier
                verifier = EvidenceVerifier()
                state = {"repository_name": repository_name, "question": question,
                         "question_type": question_type or "general", "retrieved_chunks": selected}
                initial = verifier.verify(state)
                if initial["verification_status"] == "insufficient" and not any(targets.values()):
                    present = set()
                    for chunk in initial["retrieved_chunks"]:
                        present.update(verifier.normalized_terms(chunk.get("content", "") + " " +
                                                                 str(chunk.get("relative_path") or chunk.get("file_path", ""))))
                    missing = sorted(verifier.normalized_terms(question) - present)
                    if missing:
                        recovery = " ".join(missing[:5]) + " " + question
                        if recovery.casefold() not in {q.casefold() for q in queries}:
                            followups = [recovery, *followups][:2]

            if followups:
                before = len(collected)
                collect(followups)
                queries.extend(followups)
                if len(collected) > before:
                    recovered = self.selector.select(
                        question=question, candidates=list(collected.values()),
                        expanded_queries=queries, top_k=top_k
                    )
                    if shared and initial["verification_status"] == "sufficient":
                        checked = verifier.verify({**state, "retrieved_chunks": recovered})
                        if checked["verification_status"] == "sufficient":
                            selected = recovered
                    else:
                        selected = recovered
                print(f"[AdaptiveEvidence] Recovery queries: {len(followups)} | New candidates: {len(collected)-before}")

        if GroundedEvidence.enabled() and expand and not file_name and not any(targets.values()):
            selected = GroundedEvidence.complement(
                question, selected, self.synchronizer.get_dense_chunks(repository_name),
                repository_name, question_type
            )

        if broad_question:
            print(
                "[ArchitectureAudit] Candidate files:",
                sorted({
                    chunk.get("relative_path")
                    or chunk["file_path"]
                    for chunk in collected.values()
                })
            )

            print(
                "[ArchitectureAudit] Selected evidence:",
                [
                    {
                        "file": chunk.get("relative_path")
                        or chunk["file_path"],
                        "start": chunk.get("start_line"),
                        "end": chunk.get("end_line"),
                        "rank": chunk.get("selection_rank")
                    }
                    for chunk in selected
                ]
            )

        if question_type in {
            "code_question",
            "file_question"
        }:
            selected = self.symbol_context.expand(
                repository_name=repository_name,
                question=question,
                selected=selected
            )

        elapsed = time.perf_counter() - started

        print(
            "[RetrievalPipeline] "
            f"Queries: {len(queries)} | "
            f"Candidates: {len(collected)} | "
            f"Selected: {len(selected)} | "
            f"Time: {elapsed:.4f}s"
        )

        return selected
