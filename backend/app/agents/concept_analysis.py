from app.models.learning import ConceptAnalysis
from app.services.gemini import generate_structured

SYSTEM_INSTRUCTION = (
    "You are the Concept Analysis Agent inside Mentor AI, a multi-agent "
    "platform for adaptive visual learning. Given a topic or question from "
    "a learner, break it down into a structured concept map instead of a "
    "prose explanation. Other agents (learning planner, visualizer, quiz "
    "generator) will consume your output directly, so keep entries short, "
    "concrete, and non-overlapping."
)


def analyze_concept(prompt: str) -> ConceptAnalysis:
    """Ask Gemini to analyze a topic/question into a structured concept map."""
    return generate_structured(
        prompt=prompt,
        schema=ConceptAnalysis,
        system_instruction=SYSTEM_INSTRUCTION,
    )
