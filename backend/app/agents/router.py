from app.services.question_service import QuestionService
from app.agents.state import AgentState


class AgentRouter:
    """
    Routes repository questions between deterministic,
    fast RAG, and agentic retrieval workflows.
    """

    def __init__(self):
        self.question_service = QuestionService()

    def route(self, state: AgentState) -> AgentState:

        question = state["question"]

        question_type = (
            self.question_service.classify_question(question)
        )

        simple_types = {
            "file_question",
            "code_question",
            "technology",
            "general",
            "project_structure",
            "test_inventory",
            "python_inventory",
        }

        if question_type in simple_types:
            route = "fast_rag"
        else:
            route = "agentic"

        print(
            f"[AgentRouter] Question type: {question_type} "
            f"| Route: {route}"
        )

        return {
            **state,
            "question_type": question_type,
            "route": route,
        }
