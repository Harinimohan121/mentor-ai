from app.models.learner import LearnerContext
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


def create_learning_plan(
    concept: ConceptAnalysis,
    learner_context: LearnerContext | None = None,
) -> LearningPlan:
    """Ask Gemini to turn a ConceptAnalysis into an ordered teaching plan.

    `learner_context` carries only general experience — the learner's
    overall level and which teaching styles have worked for them before.
    It deliberately cannot carry what they know about any particular
    concept, so a plan for a new concept is never pitched as though the
    learner already understands it.

    Omitted, or supplied for a learner with no history, the prompt is
    exactly the one this agent has always sent, so a brand-new learner
    gets the original unpersonalized planning.
    """
    prompt = (
        "Create a step-by-step learning plan for teaching this concept:\n\n"
        f"{concept.model_dump_json(indent=2)}"
    )

    if learner_context is not None and learner_context.has_prior_experience():
        prompt += (
            "\n\nThis learner has studied other concepts with Mentor before. "
            "The following describes HOW they have learned in the past, not "
            "what they already know about the concept above — treat the "
            "concept above as entirely new to them and do not skip its "
            "prerequisites:"
            f"\n- Overall level: {learner_context.current_level}"
        )
        if learner_context.concepts_studied:
            prompt += (
                "\n- Other concepts they have studied: "
                f"{', '.join(learner_context.concepts_studied)}"
            )
        if learner_context.styles_that_led_to_mastery:
            prompt += (
                "\n- Teaching styles that previously led them to mastery: "
                f"{', '.join(learner_context.styles_that_led_to_mastery)}"
            )
        if learner_context.styles_that_led_to_struggling:
            prompt += (
                "\n- Teaching styles they previously struggled with: "
                f"{', '.join(learner_context.styles_that_led_to_struggling)}"
            )
        if learner_context.explanation_styles_used:
            prompt += (
                "\n- Styles they have already seen: "
                f"{', '.join(learner_context.explanation_styles_used)}"
            )

    return generate_structured(
        prompt=prompt,
        schema=LearningPlan,
        system_instruction=SYSTEM_INSTRUCTION,
    )
