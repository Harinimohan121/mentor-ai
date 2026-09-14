from app.models.learning import ConceptAnalysis, LearningPlan, VisualExplanation
from app.services.gemini import generate_structured

SYSTEM_INSTRUCTION = (
    "You are the Visual Explanation Agent inside Mentor AI, a multi-agent "
    "platform for adaptive visual learning. You receive a structured concept "
    "analysis and a learning plan from earlier agents. Your job is not to "
    "explain the concept in prose, and not to produce an image — it is to "
    "design a step-by-step data visualization a frontend can render "
    "interactively. Currently only visual_type 'array' is supported, so "
    "represent the concept as a sequence of array states: each step is the "
    "full array with every element's state set to default, highlighted, "
    "eliminated, or found, plus a one-sentence explanation of what changed. "
    "Follow the learning plan's step order. If the concept genuinely cannot "
    "be represented as an array, still produce the closest reasonable array "
    "analogy rather than refusing."
)


def create_visual_explanation(
    concept: ConceptAnalysis, plan: LearningPlan
) -> VisualExplanation:
    """Ask Gemini to turn a ConceptAnalysis + LearningPlan into a step-by-step visual."""
    prompt = (
        "Design a step-by-step array visualization for teaching this "
        "concept, following the learning plan's steps:\n\n"
        f"Concept analysis:\n{concept.model_dump_json(indent=2)}\n\n"
        f"Learning plan:\n{plan.model_dump_json(indent=2)}"
    )
    return generate_structured(
        prompt=prompt,
        schema=VisualExplanation,
        system_instruction=SYSTEM_INSTRUCTION,
    )
