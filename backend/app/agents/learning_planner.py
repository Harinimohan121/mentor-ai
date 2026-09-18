from app.models.learner import ConceptLearningContext, LearnerContext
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
    concept_context: ConceptLearningContext | None = None,
) -> LearningPlan:
    """Ask Gemini to turn a ConceptAnalysis into an ordered teaching plan.

    Three situations, each adding to the one before:

      neither context        the original unpersonalized planning
      learner_context only   a returning learner meeting a NEW concept;
                             general experience only, never another
                             concept's mastery
      both                   a returning learner resuming a concept they
                             have attempted before, so that concept's own
                             history may inform the lesson

    `concept_context` is historical evidence, not current knowledge. The
    prompt says so explicitly, because a learner may well have overcome a
    misconception since, and a previously high score does not license
    skipping foundations.
    """
    if concept_context is not None:
        planned = " ".join(concept.concept.split()).casefold()
        carried = " ".join(concept_context.concept.split()).casefold()
        if planned != carried:
            raise ValueError(
                "concept_context is for "
                f"{concept_context.concept!r} but the plan is for "
                f"{concept.concept!r} — one concept's evidence must never "
                "be used to teach another"
            )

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

    if concept_context is not None:
        prompt += (
            "\n\nThis learner has attempted THIS concept before. What "
            "follows is a record of what happened last time, not a "
            "statement of what they know now:"
            f"\n- Score at their last attempt: "
            f"{concept_context.previous_mastery_score}"
            f"\n- Attempts so far: {concept_context.previous_attempts}"
        )
        if concept_context.previous_understanding:
            prompt += (
                "\n- How the last attempt was graded: "
                f"{concept_context.previous_understanding}"
            )
        if concept_context.previous_misconceptions:
            prompt += (
                "\n- Misconceptions seen in earlier attempts: "
                f"{'; '.join(concept_context.previous_misconceptions)}"
            )
        if concept_context.previous_explanation_strategies:
            prompt += (
                "\n- Teaching styles already tried on this concept: "
                f"{', '.join(concept_context.previous_explanation_strategies)}"
            )
        if concept_context.previous_adaptation_actions:
            prompt += (
                "\n- What Mentor decided after those attempts: "
                f"{', '.join(concept_context.previous_adaptation_actions)}"
            )
        prompt += (
            "\n\nPlan the next attempt accordingly. Build in a step that "
            "checks or reinforces each area they previously struggled "
            "with, but do NOT assume they still hold those "
            "misconceptions — they may have since been resolved, and the "
            "new assessment is what will establish where they actually "
            "stand. Equally, do not skip foundational steps merely "
            "because the previous score was high. Prefer an approach "
            "that differs from the styles already tried above."
        )

    return generate_structured(
        prompt=prompt,
        schema=LearningPlan,
        system_instruction=SYSTEM_INSTRUCTION,
    )
