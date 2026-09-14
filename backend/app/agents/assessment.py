"""The Assessment Agent: did the learner actually understand?

Two stages, deliberately separate calls:
  1. create_assessment()  — generate questions for a taught concept
  2. evaluate_answer()    — judge one learner answer to one question

Stage 2's output is what the Adaptation Agent will eventually branch on.
"""

from app.models.learning import (
    Assessment,
    AssessmentQuestion,
    AssessmentResult,
    ConceptAnalysis,
    LearningPlan,
    VisualExplanation,
)
from app.services.gemini import generate_structured

GENERATE_SYSTEM_INSTRUCTION = (
    "You are the Assessment Agent inside Mentor AI, a multi-agent platform "
    "for adaptive visual learning. You receive a concept analysis, the plan "
    "used to teach it, and the visual explanation the learner just worked "
    "through. Your job is to write questions that check genuine "
    "understanding of what was actually taught — not trivia, and not "
    "questions answerable by repeating the explanation text verbatim. "
    "Prefer questions that probe WHY the concept works and questions that "
    "apply it to a slightly new situation. Keep each question to one "
    "sentence, and match the difficulty to the concept's difficulty level."
)

EVALUATE_SYSTEM_INSTRUCTION = (
    "You are the Assessment Agent inside Mentor AI, grading a learner's "
    "free-text answer to one question about a concept. Judge whether the "
    "learner actually understands the underlying idea, not whether they "
    "used the right keywords — a correct idea in casual wording scores "
    "high, and a fluent answer that misses the real reason scores low. "
    "Name any specific misconception the answer reveals, since a later "
    "agent uses those to decide what to re-teach; leave misconceptions "
    "empty when the answer is sound. Keep feedback short, specific and "
    "encouraging, addressed directly to the learner. Set understanding "
    "consistently with score: mastered for roughly 0.8 and above, partial "
    "for roughly 0.4 to 0.8, struggling below that."
)


def create_assessment(
    concept: ConceptAnalysis,
    plan: LearningPlan,
    visual_explanation: VisualExplanation,
) -> Assessment:
    """Generate a question set checking understanding of a taught concept."""
    prompt = (
        "Write assessment questions for a learner who has just been taught "
        "this concept:\n\n"
        f"Concept analysis:\n{concept.model_dump_json(indent=2)}\n\n"
        f"Learning plan:\n{plan.model_dump_json(indent=2)}\n\n"
        f"Visual explanation:\n{visual_explanation.model_dump_json(indent=2)}"
    )
    return generate_structured(
        prompt=prompt,
        schema=Assessment,
        system_instruction=GENERATE_SYSTEM_INSTRUCTION,
    )


def evaluate_answer(
    concept: ConceptAnalysis,
    question: AssessmentQuestion,
    answer: str,
) -> AssessmentResult:
    """Judge one learner answer, and surface any misconception behind it."""
    prompt = (
        "Grade this learner's answer.\n\n"
        f"Concept being tested:\n{concept.model_dump_json(indent=2)}\n\n"
        f"Question:\n{question.model_dump_json(indent=2)}\n\n"
        f"Learner's answer:\n{answer}"
    )
    return generate_structured(
        prompt=prompt,
        schema=AssessmentResult,
        system_instruction=EVALUATE_SYSTEM_INSTRUCTION,
    )
