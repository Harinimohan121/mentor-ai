"""Coordinates the agent pipeline so main.py doesn't have to.

Two phases, because adapting requires something to adapt to:

  build_learning_session()    Concept -> Plan -> Visual -> Assessment
                              (the learner has not answered anything yet)

  process_learner_answer()    Evaluate -> Adapt -> (re-explain if asked)
                              (runs once the learner submits an answer)

Deliberately stateless: nothing here remembers a learner between calls, so
there is no attempt counter and no re-explain loop yet. The Adaptation
Agent's decision is returned to the caller rather than executed, and the
caller drives the next step. Attempt limits and re-teaching strategies
belong with the session/database layer, not here.

main.py should only ever call functions from this module for multi-agent
flows; it should never import two agents itself and call them in sequence.
"""

from app.agents.adaptation import decide_adaptation
from app.agents.assessment import create_assessment, evaluate_answer
from app.agents.concept_analysis import analyze_concept
from app.agents.learning_planner import create_learning_plan
from app.agents.visual_explanation import create_visual_explanation
from app.models.learning import (
    AdaptationOutcome,
    AssessmentQuestion,
    ConceptAnalysis,
    LearningPlan,
    LearningSession,
    VisualExplanation,
)


def build_learning_session(prompt: str) -> LearningSession:
    """Teach a concept: analyze it, plan it, visualize it, then ask about it."""
    concept = analyze_concept(prompt)
    plan = create_learning_plan(concept)
    visual_explanation = create_visual_explanation(concept, plan)
    assessment = create_assessment(concept, plan, visual_explanation)
    return LearningSession(
        concept=concept,
        plan=plan,
        visual_explanation=visual_explanation,
        assessment=assessment,
    )


def process_learner_answer(
    concept: ConceptAnalysis,
    plan: LearningPlan,
    visual_explanation: VisualExplanation,
    question: AssessmentQuestion,
    answer: str,
) -> AdaptationOutcome:
    """Grade the learner's answer, decide what to change, then act on it.

    The Adaptation Agent only decides; interpreting its decision happens
    here. re_explain routes back through the Visual Explanation Agent,
    carrying the style and misconception the decision asked for — so the
    agent that makes explanations still makes this one.
    """
    result = evaluate_answer(concept, question, answer)
    decision = decide_adaptation(concept, plan, visual_explanation, result)

    next_visual_explanation = None
    if decision.action == "re_explain":
        next_visual_explanation = create_visual_explanation(
            concept,
            plan,
            explanation_style=decision.new_explanation_style,
            target_misconception=decision.target_misconception,
            difficulty=decision.difficulty,
        )

    return AdaptationOutcome(
        result=result,
        decision=decision,
        next_visual_explanation=next_visual_explanation,
    )
