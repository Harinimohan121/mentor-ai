"""The Adaptation Agent: what should Mentor change next?

This agent decides, it does not teach. It returns an AdaptationDecision and
the orchestrator invokes whichever agent carries that decision out — so
re-explaining still goes through the Visual Explanation Agent rather than
being short-circuited here.
"""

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


def decide_adaptation(
    concept: ConceptAnalysis,
    plan: LearningPlan,
    visual_explanation: VisualExplanation,
    result: AssessmentResult,
) -> AdaptationDecision:
    """Decide what Mentor should change, based on how the learner performed."""
    prompt = (
        "Decide what Mentor should do next for this learner.\n\n"
        f"Concept taught:\n{concept.model_dump_json(indent=2)}\n\n"
        f"Plan used:\n{plan.model_dump_json(indent=2)}\n\n"
        "Visual explanation already shown (style to move away from if "
        f"re-explaining):\n{visual_explanation.model_dump_json(indent=2)}\n\n"
        f"How the learner performed:\n{result.model_dump_json(indent=2)}"
    )
    return generate_structured(
        prompt=prompt,
        schema=AdaptationDecision,
        system_instruction=SYSTEM_INSTRUCTION,
    )
