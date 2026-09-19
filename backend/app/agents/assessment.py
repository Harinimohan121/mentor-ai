"""The Assessment Agent: did the learner actually understand?

Two stages, deliberately separate calls:
  1. create_assessment()  — generate questions for a taught concept
  2. evaluate_answer()    — judge one learner answer to one question

Stage 2's output is what the Adaptation Agent will eventually branch on.
"""

from app.models.learner import ConceptLearningContext
from app.models.learning import (
    Assessment,
    AssessmentQuestion,
    AssessmentResult,
    ConceptAnalysis,
    LearningPlan,
    VisualExplanation,
    validate_assessment_result,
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
    "for roughly 0.4 to 0.8, struggling below that.\n\n"
    "Every field describes THIS answer and nothing else. score is "
    "continuous evidence of how well the answer demonstrated the idea; "
    "understanding is your qualitative reading of that same answer. Judge "
    "both from the answer together so they agree — do not pick one and "
    "then invent the other independently. score must lie between 0.0 and "
    "1.0. List a misconception only if this answer actually revealed it; "
    "an empty list is the correct output for a sound answer, and anything "
    "you may infer about the learner's past is not evidence of what they "
    "just wrote. Feedback must say something substantive about this "
    "answer — never blank."
)


def create_assessment(
    concept: ConceptAnalysis,
    plan: LearningPlan,
    visual_explanation: VisualExplanation,
    concept_context: ConceptLearningContext | None = None,
) -> Assessment:
    """Generate a question set checking understanding of a taught concept.

    `concept_context` is supplied only when this learner has attempted
    this same concept before. It lets the questions check whether an
    earlier misconception has since been resolved, which is the only way
    Mentor finds out — a re-explanation alone proves nothing.

    Omitted, the prompt is exactly the one this agent has always sent, so
    a concept the learner is meeting for the first time is assessed as
    before.
    """
    if concept_context is not None:
        concept_context.ensure_is_about(concept.concept_id)

    prompt = (
        "Write assessment questions for a learner who has just been taught "
        "this concept:\n\n"
        f"Concept analysis:\n{concept.for_prompt()}\n\n"
        f"Learning plan:\n{plan.model_dump_json(indent=2)}\n\n"
        f"Visual explanation:\n{visual_explanation.model_dump_json(indent=2)}"
    )

    if concept_context is not None:
        prompt += (
            "\n\nRESUMED-CONCEPT ASSESSMENT CONTEXT\n"
            "This learner has studied this concept before. What follows is "
            "historical evidence from those earlier attempts. It describes "
            "what was true then, NOT what the learner understands now — "
            "they may well have resolved it since."
            f"\n- Score at their last attempt: "
            f"{concept_context.previous_mastery_score}"
            f"\n- Attempts so far: {concept_context.previous_attempts}"
        )
        if concept_context.previous_understanding:
            prompt += (
                "\n- How the last attempt was graded: "
                f"{concept_context.previous_understanding}"
            )
        if concept_context.active_misconceptions:
            prompt += (
                "\n- Misconceptions observed before and not yet disproved:\n"
                + "\n".join(
                    f"  * {text}"
                    for text in concept_context.active_misconceptions
                )
            )
        prompt += (
            "\n\nUse this to decide what is worth checking again. Include "
            "at least one question able to reveal whether an important "
            "misconception listed above has actually been resolved — a "
            "question the learner answers differently depending on whether "
            "they now understand it. Word such questions neutrally: never "
            "state or hint at what the learner previously got wrong, and "
            "never imply they are still wrong. Keep assessing the concept "
            "broadly too; most questions should cover the concept as a "
            "whole rather than past errors."
            "\n\nFor each question written to check one of the "
            "misconceptions listed above, set its misconception_target to "
            "that misconception's text copied EXACTLY as written above, "
            "character for character. Do not paraphrase, shorten or "
            "reword it — it is matched literally, and an altered copy "
            "matches nothing. Leave misconception_target null on every "
            "other question. It is internal bookkeeping and is never "
            "shown to the learner."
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
    """Judge one learner answer, and surface any misconception behind it.

    misconception_target is withheld from the prompt on purpose. Telling
    the grader which misconception a question was probing for would prime
    it to report exactly that, so a learner who had actually resolved it
    would still be marked as holding it — and the resolution signal this
    field exists to produce would be worthless.

    The result is validated before being returned, so nothing downstream
    ever sees a grade that breaks the contract. Validation happens here
    rather than in the orchestrator so every caller is covered, including
    the single-agent debug route.
    """
    prompt = (
        "Grade this learner's answer.\n\n"
        f"Concept being tested:\n{concept.for_prompt()}\n\n"
        "Question:\n"
        f"{question.model_dump_json(indent=2, exclude={'misconception_target'})}"
        f"\n\nLearner's answer:\n{answer}"
    )
    result = generate_structured(
        prompt=prompt,
        schema=AssessmentResult,
        system_instruction=EVALUATE_SYSTEM_INSTRUCTION,
    )
    return validate_assessment_result(result)
