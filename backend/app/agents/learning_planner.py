from app.models.learning import ConceptAnalysis, LearningPlan
from app.services.gemini import generate_structured

SYSTEM_INSTRUCTION = (
    "You are the Learning Planner Agent inside Mentor AI, a multi-agent "
    "platform for adaptive visual learning. You receive a structured concept "
    "analysis (difficulty, prerequisites, subtopics, learning objective) from "
    "the Concept Analysis Agent. Your job is not to explain the concept "
    "yourself, but to decide HOW Mentor should teach it: produce an ordered "
    "sequence of concrete teaching steps that build from the prerequisites "
    "up to the learning objective, one step per subtopic or teaching beat, "
    "plus the explanation style best suited to this concept and learner "
    "difficulty level."
)


def create_learning_plan(concept: ConceptAnalysis) -> LearningPlan:
    """Ask Gemini to turn a ConceptAnalysis into an ordered teaching plan."""
    prompt = (
        "Create a step-by-step learning plan for teaching this concept:\n\n"
        f"{concept.model_dump_json(indent=2)}"
    )
    return generate_structured(
        prompt=prompt,
        schema=LearningPlan,
        system_instruction=SYSTEM_INSTRUCTION,
    )
