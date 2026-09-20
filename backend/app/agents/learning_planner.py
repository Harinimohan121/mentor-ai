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


def _learner_wide_block(learner_context: LearnerContext) -> str:
    """How this learner has learned OTHER concepts.

    Labelled separately from concept history so the model cannot read
    general experience as knowledge of the concept being planned.
    """
    block = (
        "\n\nLEARNER-WIDE CONTEXT"
        "\nHow this learner has learned OTHER concepts. Use it to choose a "
        "teaching approach. It says nothing about the concept above — "
        "unless a concept-specific section follows, treat that concept as "
        "new to them and do not skip its prerequisites."
        f"\n- Overall level: {learner_context.current_level}"
    )
    if learner_context.concepts_studied:
        block += (
            "\n- Other concepts they have studied: "
            f"{', '.join(learner_context.concepts_studied)}"
        )
    if learner_context.styles_that_led_to_mastery:
        block += (
            "\n- Styles that previously led them to mastery: "
            f"{', '.join(learner_context.styles_that_led_to_mastery)}"
        )
    if learner_context.styles_that_led_to_struggling:
        block += (
            "\n- Styles they previously struggled with: "
            f"{', '.join(learner_context.styles_that_led_to_struggling)}"
        )
    if learner_context.explanation_styles_used:
        block += (
            "\n- Styles they have already seen: "
            f"{', '.join(learner_context.explanation_styles_used)}"
        )
    return block


def _concept_history_block(concept_context: ConceptLearningContext) -> str:
    """What this learner has already done on THIS concept.

    Only ever rendered when such history exists, so a concept the learner
    has never attempted gets no section at all and nothing can be
    invented about it.
    """
    block = (
        "\n\nCONCEPT-SPECIFIC HISTORICAL CONTEXT"
        "\nThis learner has attempted THIS concept before. Everything "
        "below was recorded by the system from earlier attempts. Treat it "
        "as evidence for planning, not as a certain statement of what the "
        "learner understands right now."
        "\n- Mastery estimate after their last attempt: "
        f"{concept_context.previous_mastery_score}"
        f"\n- Attempts so far: {concept_context.previous_attempts}"
    )
    if concept_context.previous_understanding:
        block += (
            "\n- How the last attempt was graded: "
            f"{concept_context.previous_understanding}"
        )
    if concept_context.active_misconceptions:
        block += (
            "\n- Misconceptions observed and not yet disproved: "
            f"{'; '.join(concept_context.active_misconceptions)}"
        )
    if concept_context.resolved_misconceptions:
        block += (
            "\n- Misconceptions a later targeted check showed were cleared: "
            f"{'; '.join(concept_context.resolved_misconceptions)}"
        )
    if concept_context.previous_explanation_strategies:
        block += (
            "\n- Teaching styles already tried on this concept: "
            f"{', '.join(concept_context.previous_explanation_strategies)}"
        )
    if concept_context.previous_adaptation_actions:
        block += (
            "\n- What Mentor decided after those attempts: "
            f"{', '.join(concept_context.previous_adaptation_actions)}"
        )
    return block


def _how_to_use_the_evidence(concept_context: ConceptLearningContext) -> str:
    """Turn the recorded evidence into planning guidance.

    The mastery bands are working heuristics for this system, not
    validated educational measurements, and the prompt says so — a
    number near a boundary should not be read as a verdict.

    Strategy advice is conditional rather than blanket: a style that
    preceded struggling is a reason to try something else, while one that
    preceded mastery is a reason it suits this learner. A flat 'use a
    different style' rule would push the planner away from an approach
    already shown to work.
    """
    guidance = (
        "\n\nHOW TO USE THIS EVIDENCE"
        "\nThe bands below are working heuristics for this system, not "
        "validated educational measurements. Weigh the whole picture "
        "rather than treating any single number as a verdict."
        "\n- Mastery around 0.4 or below suggests substantial difficulty: "
        "break the concept into smaller steps, lead with concrete "
        "examples, revisit the prerequisites, and reduce abstraction."
        "\n- Mastery roughly between 0.4 and 0.8 suggests partial "
        "understanding: target the specific gaps and include guided "
        "practice rather than re-teaching everything from scratch."
        "\n- Mastery around 0.8 or above suggests solid understanding: "
        "avoid repeating what they have already demonstrated, and move "
        "toward application or a more demanding treatment."
        "\n- Do not skip foundational steps merely because a previous "
        "score was high."
    )
    if concept_context.active_misconceptions:
        guidance += (
            "\n- The misconceptions listed as not yet disproved are the "
            "most useful signal here: design steps that confront the "
            "underlying idea directly. Do not assume the learner still "
            "holds them — they may have moved on — but make the point "
            "clearly enough that the next assessment can settle it."
        )
    if concept_context.resolved_misconceptions:
        guidance += (
            "\n- The misconceptions listed as cleared are history, not "
            "current errors. Do not re-teach them as though the learner "
            "still holds them; move forward instead."
        )
    if concept_context.previous_explanation_strategies:
        guidance += (
            "\n- Where a style already tried on this concept was followed "
            "by struggling, treat that as a reason to try a different "
            "approach. Where a style was followed by mastery, treat it as "
            "evidence that approach suits this learner and reusing it is "
            "reasonable."
        )
    guidance += (
        "\n\nPlan the next attempt from this evidence. The plan is for the "
        "learner to work through, so do not quote the recorded history or "
        "tell them what they previously got wrong."
    )
    return guidance


def _raise_difficulty_block(difficulty: str) -> str:
    """Tell the planner the Adaptation Agent asked for a harder lesson.

    A direction, not a replacement for the evidence above it: the
    decision says which way to move, the learner's record still says how
    to get there. Stated explicitly because the evidence alone can read
    as an argument for consolidation — a blended mastery of 0.7 sits in
    the band that asks for guided practice, even when the answer that
    produced it was strong enough to earn a step up.
    """
    return (
        "\n\nADAPTATION DIRECTION — raise the difficulty"
        "\nThe Adaptation Agent judged, from the answer this learner just "
        "gave, that they have demonstrated enough understanding at the "
        "previous level to be challenged further. Plan the next lesson on "
        f"the SAME concept at this level: {difficulty}."
        "\n- They have already shown they can do this at the earlier "
        "level. Do not fall back to remedial teaching or rebuild from the "
        "basics unless the evidence above genuinely shows a gap."
        "\n- Do not restate the previous plan in harder words. The steps "
        "themselves should ask more of the learner — application, edge "
        "cases, reasoning they supply rather than read."
        "\n- Keep the concept the same. This is a harder treatment of it, "
        "not a different topic."
        "\n- The evidence above still applies. Use what is known about how "
        "this learner learns when choosing how to raise the demand."
    )


def _reteach_block(
    misconception: str | None, avoid_style: str | None
) -> str:
    """Tell the planner the Adaptation Agent asked for a second attempt.

    The mirror of _raise_difficulty_block, for the other direction. Like
    that one it sets a direction and leaves the evidence above to decide
    how to get there: the concept history already lists which styles have
    been tried and how those attempts were graded, so this only has to
    say what the decision concluded.

    `avoid_style` is the approach the learner has just worked through
    without success. Named rather than merely implied, because 'try
    something different' is advice a planner can follow only if it knows
    what it is being asked to differ from. It is a reason to change, not
    a prohibition — a style that preceded mastery on other concepts may
    still be the right one here, and the evidence above says which.
    """
    block = (
        "\n\nADAPTATION DIRECTION — teach it again, differently"
        "\nThe Adaptation Agent judged, from the answers this learner just "
        "gave, that this concept has not landed. Plan a second attempt at "
        "the SAME concept."
    )
    if misconception:
        block += (
            "\n- Build the plan around correcting this specific "
            f"misunderstanding: {misconception}"
            "\n  Give it a step of its own, early, and make the step "
            "confront the idea directly rather than restating the concept "
            "and hoping the point lands on the way past."
        )
    if avoid_style:
        block += (
            f"\n- The approach already tried was: {avoid_style}. It did not "
            "work for this learner on this concept, so repeating it is "
            "unlikely to help. Choose a different one unless the evidence "
            "above gives a specific reason to keep it."
        )
    block += (
        "\n- Do not simply restate the previous plan in different words. "
        "A second attempt that teaches the same thing the same way is the "
        "same attempt."
        "\n- Do not start further back than the evidence warrants. The "
        "learner got some of it; rebuilding from nothing wastes what they "
        "already have."
    )
    return block


def create_learning_plan(
    concept: ConceptAnalysis,
    learner_context: LearnerContext | None = None,
    concept_context: ConceptLearningContext | None = None,
    raise_difficulty_to: str | None = None,
    reteach_misconception: str | None = None,
    avoid_explanation_style: str | None = None,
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

    `raise_difficulty_to` carries an AdaptationDecision that asked for a
    greater challenge. It sets the direction; the contexts above still
    decide how to get there. Omitted, planning is unchanged.
    """
    if concept_context is not None:
        concept_context.ensure_is_about(concept.concept_id)

    prompt = (
        "Create a step-by-step learning plan for teaching this concept:\n\n"
        f"{concept.for_prompt()}"
    )

    if learner_context is not None and learner_context.has_prior_experience():
        prompt += _learner_wide_block(learner_context)

    if concept_context is not None:
        prompt += _concept_history_block(concept_context)
        prompt += _how_to_use_the_evidence(concept_context)

    if raise_difficulty_to is not None:
        prompt += _raise_difficulty_block(raise_difficulty_to)

    if reteach_misconception is not None or avoid_explanation_style is not None:
        prompt += _reteach_block(
            reteach_misconception, avoid_explanation_style
        )

    return generate_structured(
        prompt=prompt,
        schema=LearningPlan,
        system_instruction=SYSTEM_INSTRUCTION,
    )
