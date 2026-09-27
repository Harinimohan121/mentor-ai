"""The Adaptation Agent: what should Mentor change next?

This agent decides, it does not teach. It returns an AdaptationDecision and
the orchestrator invokes whichever agent carries that decision out — so
re-explaining still goes through the Visual Explanation Agent rather than
being short-circuited here.

It is also not a second Learning Planner. The Planner answers "how should
this learner be taught?" from accumulated evidence; this agent answers
"what should happen next?" from the answer just given.
"""

from app.models.learner import ConceptLearningContext
from app.models.learning import (
    AdaptationDecision,
    AssessmentResult,
    ConceptAnalysis,
    LearningPlan,
    VisualExplanation,
)
from app.services.gemini import generate_structured

SYSTEM_INSTRUCTION = (
    "You are the Adaptation Agent inside Mentor AI, a multi-agent platform "
    "for adaptive visual learning. You receive how a concept was taught "
    "(the learning plan and the visual explanation the learner worked "
    "through) and how the learner then performed (the assessment result, "
    "including any misconceptions). Your job is ONLY to decide what Mentor "
    "should do next — never to explain the concept or write teaching "
    "content yourself, since other agents do that.\n\n"
    "Choose the action that fits the evidence: re_explain when the learner "
    "struggled or holds a misconception, and in that case name the "
    "misconception to target and a genuinely DIFFERENT explanation style "
    "from the one already tried; increase_difficulty when they clearly "
    "mastered it and would be under-challenged by repeating the same "
    "level; move_to_next when they have mastered it and the concept is "
    "complete; reassess when the answer was too short or ambiguous to "
    "judge. Set target_misconception and new_explanation_style to null "
    "when the action does not call for re-teaching. Set difficulty to the "
    "level the next step should target: step down or hold when the learner "
    "struggled, step up only on demonstrated mastery."
)

ADAPTATION_RULES = (
    "\n\nADAPTATION RULES"
    "\nDecide from the ASSESSMENT RESULT first. It is what the learner "
    "just demonstrated; anything under learner-model history is background "
    "and must not override it."
    "\n- 'struggling': the learner did not demonstrate the idea. Support "
    "them — generally re_explain, targeting what the answer actually "
    "missed. Do not advance them and do not raise the difficulty."
    "\n- 'partial': they demonstrated some understanding. Do not restart "
    "from zero. Target the specific gap, or reassess if the answer was too "
    "thin to read."
    "\n- 'mastered' with no misconception in this answer: do not repeat "
    "what they have just shown they can do. Move them on or raise the "
    "challenge."
    "\n- Where the answer shows a misconception, the next teaching should "
    "address that idea, and target_misconception should name it."
    "\n- Prefer an explanation style different from the one already tried "
    "when re-explaining; that style is listed under what was taught."
)

OUTPUT_REQUIREMENTS = (
    "\n\nOUTPUT REQUIREMENTS"
    "\n- 'reason' must cite what this answer actually showed. "
    "'The learner needs more practice' is too vague, and reasoning only "
    "from past attempts ignores the evidence in front of you."
    "\n- Decide the next action and nothing else. You do not update "
    "mastery, resolve misconceptions or write any learner state — the "
    "learner model does that from the same evidence, separately."
    "\n- Do not design the lesson. Naming a style and a target is enough; "
    "the Learning Planner and Visual Explanation Agent build the teaching."
    "\n- Nothing here is shown to the learner, so do not write feedback "
    "addressed to them or quote their history back at them."
)


def _assessment_block(result: AssessmentResult) -> str:
    """The learner's current demonstrated performance — the primary evidence.

    Rendered first and field by field rather than dumped as JSON at the
    end of the prompt, because this is the evidence the decision is
    supposed to turn on.
    """
    block = (
        "\n\nASSESSMENT RESULT — what the learner just demonstrated"
        "\nThis is the evidence from the answer they have only now given. "
        "It is the primary basis for your decision."
        f"\n- Score on this answer: {result.score}"
        f"\n- How this answer was graded: {result.understanding}"
    )
    if result.misconceptions:
        block += (
            "\n- Misconceptions this answer actually revealed:\n"
            + "\n".join(f"    * {text}" for text in result.misconceptions)
        )
    else:
        block += (
            "\n- Misconceptions this answer revealed: none. The answer "
            "showed no specific misunderstanding."
        )
    return block


def _teaching_block(
    concept: ConceptAnalysis,
    plan: LearningPlan,
    visual_explanation: VisualExplanation,
) -> str:
    """What the learner was taught before answering."""
    steps = "\n".join(
        f"    {number}. {step}" for number, step in enumerate(plan.steps, 1)
    )
    return (
        "\n\nLEARNING CONTEXT — what the learner was taught"
        f"\nConcept:\n{concept.for_prompt()}"
        f"\n\nExplanation style already used: {plan.explanation_style}"
        f"\nTeaching steps they worked through:\n{steps}"
        f"\nVisualization shown: {visual_explanation.title} — "
        f"{visual_explanation.description} "
        f"({len(visual_explanation.steps)} frames)"
    )


def _history_block(concept_context: ConceptLearningContext) -> str:
    """Prior learner-model state, explicitly subordinate to the new answer.

    Labelled as background and as recorded state rather than current
    evidence, so an old open misconception is not mistaken for something
    this answer demonstrated, and an old high mastery does not argue
    away a weak answer.
    """
    block = (
        "\n\nLEARNER-MODEL HISTORY — recorded before this answer"
        "\nBackground only. It describes earlier attempts, not the answer "
        "above. Where the two disagree, the assessment result is what "
        "happened now and takes precedence."
        "\n- Accumulated mastery estimate before this answer: "
        f"{concept_context.previous_mastery_score}"
        "\n- Attempts on this concept before this one: "
        f"{concept_context.previous_attempts}"
    )
    if concept_context.active_misconceptions:
        block += (
            "\n- Misconceptions left open by earlier attempts:\n"
            + "\n".join(
                f"    * {text}"
                for text in concept_context.active_misconceptions
            )
            + "\n  These are prior records, NOT evidence from the current "
            "answer. Only the assessment result above says what this "
            "answer revealed; do not treat an open record as though the "
            "learner has just demonstrated it again."
        )
    if concept_context.resolved_misconceptions:
        block += (
            "\n- Misconceptions a previous targeted check cleared:\n"
            + "\n".join(
                f"    * {text}"
                for text in concept_context.resolved_misconceptions
            )
        )
    if concept_context.previous_explanation_strategies:
        block += (
            "\n- Styles already tried on this concept: "
            f"{', '.join(concept_context.previous_explanation_strategies)}"
        )
    return block


class AdaptationDecisionInvalid(ValueError):
    """The decision contradicts the evidence it was supposed to follow.

    A ValueError subclass, so anything that already caught ValueError
    here still does. Named so the API can tell "the model returned a
    decision that broke the rules" apart from a genuine programming
    error, and answer the first with a retryable invalid-output failure
    instead of an unexplained 500.
    """


def _validate_decision(
    decision: AdaptationDecision, result: AssessmentResult
) -> None:
    """Reject the two decisions that contradict the evidence outright.

    Deliberately narrow. Most of the choice is the agent's: partial
    understanding can justify any action, and a mastered answer that
    still revealed a misconception can justify re-teaching it. Only
    advancing a learner who just failed, and re-teaching one who just
    succeeded cleanly, are refused.

    Raising rather than silently correcting: a contradiction here means
    the decision was not grounded in the evidence, and quietly
    substituting a different action would hide that.
    """
    if result.understanding == "struggling" and decision.action in (
        "move_to_next",
        "increase_difficulty",
    ):
        raise AdaptationDecisionInvalid(
            f"adaptation chose {decision.action!r} for an answer graded "
            "'struggling' — a learner who has just failed to demonstrate "
            "the idea cannot be advanced or given harder material"
        )

    if (
        result.understanding == "mastered"
        and not result.misconceptions
        and decision.action == "re_explain"
    ):
        raise AdaptationDecisionInvalid(
            "adaptation chose 're_explain' for an answer graded 'mastered' "
            "with no misconception revealed — there is nothing in this "
            "answer to re-teach"
        )


def decide_adaptation(
    concept: ConceptAnalysis,
    plan: LearningPlan,
    visual_explanation: VisualExplanation,
    result: AssessmentResult,
    concept_context: ConceptLearningContext | None = None,
) -> AdaptationDecision:
    """Decide what Mentor should change, based on how the learner performed.

    `result` is the primary evidence: it is what the learner demonstrated
    on the answer just given. `concept_context`, when supplied, is the
    learner-model state recorded BEFORE that answer, and is presented to
    the model as background that the new evidence outranks.

    The returned decision is checked against the result for outright
    contradiction before being handed back.
    """
    prompt = (
        "Decide what Mentor should do next for this learner."
        + _assessment_block(result)
        + _teaching_block(concept, plan, visual_explanation)
    )
    if concept_context is not None:
        prompt += _history_block(concept_context)
    prompt += ADAPTATION_RULES + OUTPUT_REQUIREMENTS

    decision = generate_structured(
        prompt=prompt,
        schema=AdaptationDecision,
        system_instruction=SYSTEM_INSTRUCTION,
    )
    _validate_decision(decision, result)
    return decision
