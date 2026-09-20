"""Coordinates the agent pipeline so main.py doesn't have to.

Two phases, because adapting requires something to adapt to:

  build_learning_session()         Concept -> Explanation -> Plan ->
                                   Visual -> Assessment
                                   (the learner has answered nothing yet;
                                   their general context personalizes it)

  process_assessment_submission()  Mark -> Evaluate -> Adapt -> record
                                   against the learner model -> carry out
                                   the decision
                                   (runs once the learner submits)

Only the submission phase touches the learner model: asking to be taught
something says nothing about what the learner knows, so /learn records
nothing. The evidence comes from a completed assessment.

Deliberately stateless apart from two in-memory services — the learner
model, which is what Mentor remembers about people, and the assessment
store, which holds the answer key so it never reaches the browser.
Nothing here remembers a session between calls, so there is no attempt
counter and no re-explain loop yet; the caller drives the next step.

main.py should only ever call functions from this module for multi-agent
flows; it should never import two agents itself and call them in sequence.
"""

import logging

from app.agents.adaptation import decide_adaptation
from app.agents.assessment import create_assessment, evaluate_assessment
from app.agents.concept_analysis import analyze_concept
from app.agents.concept_explanation import create_concept_explanation
from app.agents.learning_planner import create_learning_plan
from app.agents.visual_explanation import create_visual_lesson
from app.models.learning import (
    NEXT_LESSON_UNAVAILABLE,
    AdaptationOutcome,
    AdaptationTrace,
    AssessmentSubmission,
    ConceptAnalysis,
    LearningPlan,
    LearningSession,
    NextLessonState,
    VisualExplanation,
    VisualLesson,
    grade_submission,
)
from app.services.assessment_store import (
    get_assessment,
    record_outcome,
    recorded_outcome,
    store_assessment,
)
from app.services.learner_model import (
    build_concept_context,
    build_learner_context,
    update_learner_from_result,
)
from app.services.lesson_video import request_lesson_video
from app.services.observability import Timings, event
from app.services import observability

logger = logging.getLogger(__name__)


def build_learning_session(learner_id: str, prompt: str) -> LearningSession:
    """Teach a concept: analyze it, explain it, plan it, visualize it, ask about it.

    Both ways of learning the concept are produced. The learner picks
    between reading the explanation and watching the visualization once
    they can see what the concept is, and Mentor does not know in advance
    which they will choose — so it cannot generate only one. That costs a
    model call the learner may never look at, which is the price of
    letting them choose after seeing the concept rather than before.

    The learner's accumulated general experience informs the plan and how
    the explanation is pitched. Only general experience: LearnerContext
    cannot carry another concept's mastery, so asking about Heaps after
    struggling at Binary Search does not start Heaps at a handicap.

    Still records nothing against the learner. A profile is created if
    this learner is new, but requesting a lesson is not evidence of
    learning — concept_progress stays empty until an assessment is graded
    in process_assessment_submission().
    """
    timings = Timings()
    event(observability.LEARNING_REQUEST_STARTED, learner_id=learner_id,
          prompt_characters=len(prompt))

    learner_context = build_learner_context(learner_id)

    with timings.measure("concept_analysis"):
        concept = analyze_concept(prompt)
    event(observability.CONCEPT_ANALYZED, concept_id=concept.concept_id,
          difficulty=concept.difficulty)

    # Only now can prior progress be looked up: the canonical
    # concept_id is derived from the agent's concept name, not from
    # the learner's raw prompt.
    # None here means this concept is new to them, which is exactly what
    # keeps a new concept free of any other concept's evidence.
    concept_context = build_concept_context(learner_id, concept.concept_id)

    explanation = create_concept_explanation(
        concept,
        learner_context=learner_context,
        concept_context=concept_context,
    )
    plan = create_learning_plan(
        concept,
        learner_context=learner_context,
        concept_context=concept_context,
    )
    # The agent produces the full semantic lesson; the frames the
    # frontend draws are projected from it rather than generated
    # separately, so the two can never describe different teaching.
    with timings.measure("visual_lesson"):
        visual_lesson = create_visual_lesson(concept, plan)
    visual_explanation = visual_lesson.for_frames()
    event(observability.LESSON_GENERATED, concept_id=concept.concept_id,
          scenes=len(visual_lesson.scenes))

    # The lesson is already written, so the video is made from it rather
    # than by asking anything to generate one. This never raises: a
    # lesson whose video fails is still a lesson, and the learner gets
    # the explanation, the frames and the assessment regardless.
    video = request_lesson_video(visual_lesson)
    event(observability.VIDEO_JOB_CREATED, job_id=video.job_id,
          status=video.status)

    # Deliberately the projection, not the lesson. The assessment prompt
    # already carries the concept, the plan and the written explanation;
    # adding the full scene graph would multiply its size for questions
    # that are about the teaching, not about the diagram's structure.
    assessment = create_assessment(
        concept,
        plan,
        visual_explanation,
        explanation=explanation,
        concept_context=concept_context,
    )

    # The generated assessment carries its own answer key, so it stays
    # here; the learner gets the questions and a handle to the rest.
    assessment_id = store_assessment(learner_id, concept.concept_id, assessment)
    event(observability.LEARNING_REQUEST_COMPLETED,
          concept_id=concept.concept_id, **timings.as_fields())

    return LearningSession(
        concept=concept,
        explanation=explanation,
        plan=plan,
        visual_explanation=visual_explanation,
        visual_lesson=visual_lesson,
        video=video,
        assessment=assessment.for_learner(assessment_id),
        learner_context=learner_context,
        concept_context=concept_context,
    )


def process_assessment_submission(
    learner_id: str,
    concept: ConceptAnalysis,
    plan: LearningPlan,
    visual_explanation: VisualExplanation,
    submission: AssessmentSubmission,
) -> AdaptationOutcome:
    """Mark the assessment, decide what to change, act, and remember.

    One submission is one attempt, however many questions it held. The
    learner model is updated exactly once here: five answers are five
    pieces of evidence about a single sitting, and recording five
    attempts would make a longer question set look like more practice.

    The Adaptation Agent only decides; interpreting its decision happens
    here. re_explain routes back through the Visual Explanation Agent,
    carrying the style and misconception the decision asked for — so the
    agent that makes explanations still makes this one. The learner model
    then records the evidence; no agent knows learners exist.

    The marking drives the grade, the grade drives the decision, and both
    drive the update. The assessment result is what the learner just
    demonstrated, the adaptation decision is what to do about it, and the
    learner model turns the same result into mastery and misconception
    state on its own terms — the decision never writes that state.
    """
    # An assessment is answered once. If this handle already has an
    # outcome against it, the attempt has already been marked and already
    # moved this learner's mastery, so the only correct answer is the one
    # given the first time. Checked before anything else, because
    # everything else has side effects.
    already = recorded_outcome(
        learner_id, concept.concept_id, submission.assessment_id
    )
    if already is not None:
        event(observability.ASSESSMENT_REPLAYED,
              concept_id=concept.concept_id)
        return already

    # Read before writing: this is the learner's state as it stood BEFORE
    # the attempt, which is what makes it background the new evidence can
    # outrank rather than a restatement of it.
    prior_context = build_concept_context(learner_id, concept.concept_id)

    # The answer key never left the server, so marking starts by fetching
    # the assessment this submission claims to answer. A handle issued
    # for a different learner or concept is refused rather than marked.
    assessment = get_assessment(
        learner_id, concept.concept_id, submission.assessment_id
    )

    review = grade_submission(assessment, submission)
    event(observability.ASSESSMENT_SUBMITTED, concept_id=concept.concept_id,
          correct=review.correct_count, total=review.total_questions)
    result = evaluate_assessment(concept, review)
    decision = decide_adaptation(
        concept, plan, visual_explanation, result,
        concept_context=prior_context,
    )

    # Record the evidence before building anything from it. This attempt
    # is part of what the next lesson should be planned against: without
    # it, a re-plan would read the learner's mastery and open
    # misconceptions as they stood BEFORE the attempt that triggered the
    # decision, and be told to raise the difficulty of someone whose
    # record still says they are struggling.
    learner = update_learner_from_result(
        learner_id=learner_id,
        concept=concept,
        assessment_result=result,
        adaptation_decision=decision,
        explanation_style=plan.explanation_style,
        checked_misconceptions=review.checked_misconceptions(assessment),
    )

    event(observability.LEARNER_UPDATED, concept_id=concept.concept_id,
          understanding=result.understanding)
    event(observability.ADAPTATION_DECIDED, action=decision.action,
          concept_id=concept.concept_id)

    # Carry out the decision rather than re-deciding it:
    #
    #   re_explain          teach it again differently, same plan
    #   increase_difficulty re-plan harder, then teach the new plan
    #   move_to_next        no next concept exists to teach yet
    #   reassess            asks for another question set, not another lesson
    #
    # Everything passed on comes from the decision untouched — the
    # orchestrator supplies no educational judgement of its own.
    next_visual_lesson = None
    next_visual_explanation = None
    next_video = None
    next_plan = None
    teaches_again = decision.action in ("increase_difficulty", "re_explain")

    if teaches_again:
        try:
            next_plan, next_visual_lesson = _build_next_teaching(
                learner_id, concept, plan, decision
            )
            next_visual_explanation = next_visual_lesson.for_frames()
            next_video = request_lesson_video(next_visual_lesson)
            next_lesson = NextLessonState(status="generated")
            event(observability.NEXT_LESSON_GENERATED,
                  action=decision.action, job_id=next_video.job_id)
        except Exception:
            # The attempt is already recorded and the grade is already
            # valid. Failing the whole request here would tell the client
            # a submission failed that in fact succeeded, and a retry
            # would mark it a second time — so the failure is reported as
            # what it is: this one piece is missing.
            logger.exception(
                "next teaching could not be generated for %s after %s",
                concept.concept_id, decision.action,
            )
            event(observability.NEXT_LESSON_UNAVAILABLE,
                  action=decision.action, concept_id=concept.concept_id)
            next_lesson = NextLessonState(
                status="unavailable", reason=NEXT_LESSON_UNAVAILABLE
            )
    else:
        next_lesson = NextLessonState(status="not_required")

    outcome = AdaptationOutcome(
        review=review,
        result=result,
        decision=decision,
        learner=learner,
        next_visual_explanation=next_visual_explanation,
        next_visual_lesson=next_visual_lesson,
        next_video=next_video,
        next_lesson=next_lesson,
        trace=_trace(
            decision, plan, next_plan, next_visual_lesson,
            prior_context, learner, concept,
        ),
    )

    # Remember what this sitting produced, so a client that retries gets
    # this answer rather than a second attempt.
    record_outcome(submission.assessment_id, outcome)
    return outcome


def _build_next_teaching(
    learner_id: str,
    concept: ConceptAnalysis,
    plan: LearningPlan,
    decision,
) -> tuple[LearningPlan, "VisualLesson"]:
    """Plan and build the lesson the decision asked for.

    Both teaching actions re-plan, and both do it against the learner's
    record as it now stands — the attempt that triggered the decision
    included. Re-explaining used to skip this and hand the original plan
    straight to the Visual Explanation Agent with a style and a
    misconception attached, which meant the agent was implementing steps
    written before the learner got anything wrong. The Planner owns how a
    concept is taught, so it is the Planner that is asked what to do
    differently.

    The evidence reaches it through the structures that already exist:
    ConceptLearningContext carries the open misconceptions, the styles
    already tried on this concept and the mastery estimate, and
    LearnerContext carries which styles have preceded mastery or
    struggling for this person generally.
    """
    # Read AFTER the update, so the plan is made against the attempt that
    # caused it rather than the state before it.
    learner_context = build_learner_context(learner_id)
    concept_context = build_concept_context(learner_id, concept.concept_id)

    if decision.action == "increase_difficulty":
        next_plan = create_learning_plan(
            concept,
            learner_context=learner_context,
            concept_context=concept_context,
            raise_difficulty_to=decision.difficulty,
        )
    else:  # re_explain
        next_plan = create_learning_plan(
            concept,
            learner_context=learner_context,
            concept_context=concept_context,
            reteach_misconception=decision.target_misconception,
            avoid_explanation_style=plan.explanation_style,
        )

    lesson = create_visual_lesson(
        concept,
        next_plan,
        explanation_style=decision.new_explanation_style,
        target_misconception=decision.target_misconception,
        difficulty=decision.difficulty,
        adaptation_action=decision.action,
    )
    return next_plan, lesson


def _trace(
    decision,
    plan: LearningPlan,
    next_plan: LearningPlan | None,
    next_lesson,
    prior_context,
    learner,
    concept: ConceptAnalysis,
) -> AdaptationTrace:
    """Record what changed, and on what evidence.

    Assembled from values already in hand. Nothing is measured, inferred
    or stored anywhere else; this exists so an adaptation can be
    inspected and tested rather than taken on trust.
    """
    progress = learner.concept_progress.get(concept.concept_id)
    return AdaptationTrace(
        action=decision.action,
        previous_lesson_title=None,
        next_lesson_title=next_lesson.title if next_lesson else None,
        previous_explanation_style=plan.explanation_style,
        next_explanation_style=next_plan.explanation_style if next_plan else None,
        targeted_misconception=decision.target_misconception,
        difficulty=decision.difficulty,
        active_misconceptions_before=(
            list(prior_context.active_misconceptions) if prior_context else []
        ),
        mastery_before=(
            prior_context.previous_mastery_score if prior_context else None
        ),
        mastery_after=progress.mastery_score if progress else None,
    )
