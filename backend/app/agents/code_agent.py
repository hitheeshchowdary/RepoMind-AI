from app.agents.state import AgentState

from app.services.retrieval_pipeline import (
    RetrievalPipeline
)


class CodeSearchAgent:

    def __init__(self):
        self.pipeline = RetrievalPipeline()

    def search(self, state: AgentState) -> AgentState:

        repository_name = state["repository_name"]
        question = state["question"]

        question_type = state.get(
            "question_type",
            "general"
        )

        retry_count = state.get("retry_count", 0)

        retrieved_chunks = self.pipeline.search(
            repository_name=repository_name,
            question=question,
            question_type=question_type,
            top_k=(
                16 if question_type in {
                    "architecture",
                    "repository_overview"
                } else 10
            ),
            additional_queries=(
                state.get("search_queries", [])
                if retry_count == 0 else []
            )
        )

        # On retry, incorporate alternative planner queries.

        if retry_count > 0:

            collected = {
                chunk["chunk_id"]: chunk
                for chunk in retrieved_chunks
            }

            queries = list(dict.fromkeys(
                state.get("search_queries", [])
            ))[:4]

            for query in queries:

                if not query.strip():
                    continue

                results = self.pipeline.search(
                    repository_name=repository_name,
                    question=query,
                    top_k=10,
                    synchronize=False,
                    expand=False
                )

                for chunk in results:

                    previous = collected.get(
                        chunk["chunk_id"]
                    )

                    if (
                        previous is None
                        or chunk["rrf_score"]
                        > previous["rrf_score"]
                    ):

                        collected[chunk["chunk_id"]] = chunk

            retrieved_chunks = self.pipeline.selector.select(
                question=question,
                candidates=list(collected.values()),
                expanded_queries=[question, *queries],
                top_k=(
                    16 if question_type in {
                        "architecture",
                        "repository_overview"
                    } else 10
                )
            )

        print(
            "[CodeSearchAgent] Hybrid evidence: "
            f"{len(retrieved_chunks)} chunks"
        )

        return {
            **state,
            "retrieved_chunks": retrieved_chunks
        }


code_search_agent = CodeSearchAgent()


def code_search_node(
    state: AgentState
) -> AgentState:

    return code_search_agent.search(state)
