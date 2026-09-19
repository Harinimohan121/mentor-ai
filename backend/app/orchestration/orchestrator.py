"""Coordinates the agent pipeline so main.py doesn't have to.

Two phases, because adapting requires something to adapt to:

  build_learning_session()    Concept -> Plan -> Visual -> Assessment
                              (the learner has not answered anything yet;
                              their general context personalizes the plan)

  process_learner_answer()    Evaluate -> Adapt -> record against the
                              learner model -> carry out the decision
                              (runs once the learner submits an answer)

Only the respond phase touches the learner model: asking to be taught
something says nothing about what the learner knows, so /learn records
nothing. The evidence comes from an answer.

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
from app.services.learner_model import (
    build_concept_context,
    build_learner_context,
    update_learner_from_result,
)


def build_learning_session(learner_id: str, prompt: str) -> LearningSession:
    """Teach a concept: analyze it, plan it, visualize it, then ask about it.

    The learner's accumulated general experience informs the plan. Only
    general experience: LearnerContext cannot carry another concept's
    mastery, so asking about Heaps after struggling at Binary Search does
    not start Heaps at a handicap.

    Still records nothing against the learner. A profile is created if this
    learner is new, but requesting a lesson is not evidence of learning —
    concept_progress stays empty until an answer is graded in
    process_learner_answer().
    """
    learner_context = build_learner_context(learner_id)

    concept = analyze_concept(prompt)

    # Only now can prior progress be looked up: the canonical
    # concept_id is derived from the agent's concept name, not from
    # the learner's raw prompt.
    # None here means this concept is new to them, which is exactly what
    # keeps a new concept free of any other concept's evidence.
    concept_context = build_concept_context(learner_id, concept.concept_id)

    plan = create_learning_plan(
        concept,
        learner_context=learner_context,
        concept_context=concept_context,
    )
    visual_explanation = create_visual_explanation(concept, plan)
    assessment = create_assessment(
        concept, plan, visual_explanation, concept_context=concept_context
    )
    return LearningSession(
        concept=concept,
        plan=plan,
        visual_explanation=visual_explanation,
        assessment=assessment,
        learner_context=learner_context,
        concept_context=concept_context,
    )


def process_learner_answer(
    learner_id: str,
    concept: ConceptAnalysis,
    plan: LearningPlan,
    visual_explanation: VisualExplanation,
    question: AssessmentQuestion,
    answer: str,
) -> AdaptationOutcome:
    """Grade the learner's answer, decide what to change, act, and remember.

    The Adaptation Agent only decides; interpreting its decision happens
    here. re_explain routes back through the Visual Explanation Agent,
    carrying the style and misconception the decision asked for — so the
    agent that makes explanations still makes this one. The learner model
    then records the evidence; no agent knows learners exist.

    The grade drives the decision, and both drive the update. The
    assessment result is what the learner just demonstrated, the
    adaptation decision is what to do about it, and the learner model
    turns the same result into mastery and misconception state on its
    own terms — the decision never writes that state.
    """
    # Read before writing: this is the learner's state as it stood BEFORE
    # the answer, which is what makes it background the new evidence can
    # outrank rather than a restatement of it.
    prior_context = build_concept_context(learner_id, concept.concept_id)

    result = evaluate_answer(concept, question, answer)
    decision = decide_adaptation(
        concept, plan, visual_explanation, result,
        concept_context=prior_context,
    )

    # Record the evidence before building anything from it. This attempt
    # is part of what the next lesson should be planned against: without
    # it, a re-plan would read the learner's mastery and open
    # misconceptions as they stood BEFORE the answer that triggered the
    # decision, and be told to raise the difficulty of someone whose
    # record still says they are struggling.
    learner = update_learner_from_result(
        learner_id=learner_id,
        concept=concept,
        assessment_result=result,
        adaptation_decision=decision,
        explanation_style=plan.explanation_style,
        checked_misconception=question.misconception_target,
    )

    # Carry out the decision rather than re-deciding it:
    #
    #   re_explain          teach it again differently, same plan
    #   increase_difficulty re-plan harder, then teach the new plan
    #   move_to_next        no next concept exists to teach yet
    #   reassess            asks for another question, not another lesson
    #
    # Everything passed on comes from the decision untouched — the
    # orchestrator supplies no educational judgement of its own.
    next_visual_explanation = None

    if decision.action == "increase_difficulty":
        # A harder lesson needs a harder plan. Reusing the original one
        # with a raised difficulty string would leave the Visual
        # Explanation Agent implementing steps written for the easier
        # treatment, so the Planner — which owns how a concept is taught
        # — is asked again, with the direction the decision set and the
        # learner's evidence as it now stands.
        harder_plan = create_learning_plan(
            concept,
            learner_context=build_learner_context(learner_id),
            concept_context=build_concept_context(
                learner_id, concept.concept_id
            ),
            raise_difficulty_to=decision.difficulty,
        )
        next_visual_explanation = create_visual_explanation(
            concept,
            harder_plan,
            difficulty=decision.difficulty,
            adaptation_action=decision.action,
        )

    elif decision.action == "re_explain":
        next_visual_explanation = create_visual_explanation(
            concept,
            plan,
            explanation_style=decision.new_explanation_style,
            target_misconception=decision.target_misconception,
            difficulty=decision.difficulty,
            adaptation_action=decision.action,
        )

    return AdaptationOutcome(
        result=result,
        decision=decision,
        learner=learner,
        next_visual_explanation=next_visual_explanation,
    )
