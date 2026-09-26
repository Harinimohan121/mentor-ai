"""Tests for cross-concept learner personalization.

The rule under test: general learning experience may inform a new
concept, but concept-specific mastery must never transfer to an
unrelated one.

No Gemini calls. The agents are replaced with stubs that record what they
were handed, so these verify orchestration and context building rather
than model output.

Run:  .venv/Scripts/python.exe tests/test_learner_context.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.agents import adaptation as adaptation_agent
from app.agents import assessment as assessment_agent
from app.agents import concept_explanation as explanation_agent
from app.agents import learning_planner as planner_agent
from app.agents import visual_explanation as visual_agent
from app.agents.learning_planner import create_learning_plan
from app.models.identity import concept_id_for
from app.models.learner import ConceptLearningContext, LearnerContext
from app.models.learning import (
    AdaptationDecision,
    AnswerOption,
    Assessment,
    AssessmentInvalid,
    AssessmentJudgement,
    AssessmentQuestion,
    AssessmentResult,
    AssessmentResultInvalid,
    AssessmentSubmission,
    AssessmentSubmissionInvalid,
    ConceptAnalysis,
    ConceptExplanation,
    ConceptExplanationInvalid,
    LearningPlan,
    LessonElement,
    LessonScene,
    MAX_QUESTIONS,
    SubmittedAnswer,
    VisualElement,
    VisualExplanation,
    VisualLesson,
    VisualStep,
    grade_submission,
    validate_assessment,
    validate_assessment_result,
    validate_concept_explanation,
)
from app.models.video import LessonVideo
from app.orchestration import orchestrator
from app.services import assessment_store, learner_model
from app.services.learner_model import (
    build_learner_context,
    reset,
    update_learner_from_result,
)

# --------------------------------------------------------------------------
# stubs: stand in for the five agents so nothing reaches Gemini
# --------------------------------------------------------------------------

captured: dict = {}


def fake_concept(name="Heap", difficulty="beginner"):
    return ConceptAnalysis(
        concept=name,
        difficulty=difficulty,
        prerequisites=["Arrays"],
        subtopics=["Heap property"],
        learning_objective=f"Understand {name}.",
    )


def fake_plan(style="diagram-driven"):
    return LearningPlan(
        steps=["step one", "step two"],
        explanation_style=style,
        estimated_steps=2,
    )


def fake_visual(title="Stub visual"):
    return VisualExplanation(
        visual_type="array",
        title=title,
        description="Stub.",
        steps=[
            VisualStep(
                step=1,
                elements=[VisualElement(value="1", state="default")],
                explanation="Stub step.",
            )
        ],
    )


def fake_lesson(title="Stub lesson"):
    """A VisualLesson that clears the real validator.

    What the visual agent produces now. fake_visual() below is still the
    projection of one — the shape the frontend and the other agents
    receive — so both builders are needed.
    """
    return VisualLesson(
        title=title,
        introduction="A stub introduction to the stub lesson.",
        scenes=[
            LessonScene(
                scene_id="stub_setup",
                purpose="setup",
                elements=[LessonElement(id="cell_1", kind="array", value="1")],
                caption="Stub caption.",
                narration="A stub narration for the first scene.",
            ),
            LessonScene(
                scene_id="stub_step",
                purpose="step",
                elements=[
                    LessonElement(
                        id="cell_1", kind="array", value="1",
                        state="highlighted",
                    )
                ],
                caption="Stub caption two.",
                narration="A stub narration for the second scene.",
            ),
        ],
    )


def fake_explanation(title="Heap"):
    """A ConceptExplanation that clears the real validator."""
    return ConceptExplanation(
        title=title,
        overview=(
            "A stub overview, written long enough to clear the minimum "
            "length the contract requires of a prose field."
        ),
        why_it_matters=(
            "Without it you would have to do the slow thing instead, "
            "which is the problem this concept removes."
        ),
        key_idea=(
            "The single idea the whole concept rests on, stated at "
            "sufficient length to be a real sentence."
        ),
        how_it_works=["First this.", "Then this.", "Finally this."],
        example=(
            "Take the values 1, 2 and 3, and follow what happens to each "
            "of them in turn."
        ),
        important_points=["It has a cost.", "It needs a precondition."],
    )


def fake_options():
    return [
        AnswerOption(id="A", text="The correct account of it"),
        AnswerOption(id="B", text="A plausible but wrong account"),
        AnswerOption(id="C", text="Another plausible but wrong account"),
        AnswerOption(id="D", text="A third plausible but wrong account"),
    ]


def fake_question(question="Why?", target=None, correct="A",
                  type="conceptual"):
    return AssessmentQuestion(
        question=question,
        options=fake_options(),
        correct_option_id=correct,
        answer_explanation="Because that is how the mechanism works.",
        type=type,
        difficulty="beginner",
        misconception_target=target,
    )


def fake_assessment(questions=None):
    """Two questions by default — the contract's minimum for a real set."""
    return Assessment(
        questions=list(questions)
        if questions
        else [fake_question(), fake_question("How?", type="application")]
    )


def fake_result(score=0.3, understanding="struggling", misconceptions=()):
    return AssessmentResult(
        score=score,
        understanding=understanding,
        misconceptions=list(misconceptions),
        feedback="stub feedback",
    )


def plain_review(assessment=None, picked="A"):
    """A marked review of the default stub assessment."""
    assessment = assessment or fake_assessment()
    return grade_submission(
        assessment,
        AssessmentSubmission(
            assessment_id="t",
            answers=[
                SubmittedAnswer(number=number, selected_option_id=picked)
                for number in range(1, len(assessment.questions) + 1)
            ],
        ),
    )


def fake_decision(action="re_explain", style=None, difficulty="beginner"):
    return AdaptationDecision(
        action=action,
        reason="stub reason",
        target_misconception=None,
        new_explanation_style=style,
        difficulty=difficulty,
    )


def install_stubs(concept_name="Heap"):
    """Swap every agent the orchestrator calls for a recording stub."""
    captured.clear()
    # Pending assessments outlive a learner reset, so clear them too —
    # otherwise handles pile up across the run.
    assessment_store.reset()

    def _analyze(prompt):
        captured["prompt"] = prompt
        return fake_concept(concept_name)

    def _explain(concept, learner_context=None, concept_context=None):
        captured["explain_concept"] = concept
        captured["explain_context"] = learner_context
        captured["explain_concept_context"] = concept_context
        captured["explain_calls"] = captured.get("explain_calls", 0) + 1
        return fake_explanation(concept.concept)

    def _plan(concept, learner_context=None, concept_context=None,
              raise_difficulty_to=None, reteach_misconception=None,
              avoid_explanation_style=None):
        captured["plan_concept"] = concept
        captured["plan_context"] = learner_context
        captured["plan_concept_context"] = concept_context
        captured["plan_raise_to"] = raise_difficulty_to
        calls = captured.get("plan_calls", 0) + 1
        captured["plan_calls"] = calls
        # Every call after the first is a re-plan, given a distinguishable
        # style so a reused original plan cannot pass as a new one.
        built = fake_plan() if calls == 1 else fake_plan(
            style=f"replanned-{calls}"
        )
        captured.setdefault("plans_built", []).append(built)
        return built

    # The orchestrator asks for the full lesson and projects it itself,
    # so this stands in for create_visual_lesson. The captured keys keep
    # their old names: what the agent is handed has not changed, only
    # what it hands back.
    def _visual(concept, plan, explanation_style=None,
                target_misconception=None, difficulty=None,
                adaptation_action=None):
        captured["visual_concept"] = concept
        captured["visual_plan"] = plan
        captured["visual_style"] = explanation_style
        captured["visual_target"] = target_misconception
        captured["visual_difficulty"] = difficulty
        captured["visual_action"] = adaptation_action
        captured["visual_calls"] = captured.get("visual_calls", 0) + 1
        return fake_lesson(title=f"generated for {adaptation_action}")

    def _assessment(concept, plan, visual, explanation=None,
                    concept_context=None):
        captured["assessment_concept"] = concept
        captured["assessment_explanation"] = explanation
        captured["assessment_concept_context"] = concept_context
        built = captured.get("stub_assessment") or fake_assessment()
        captured["assessment_built"] = built
        return built

    def _evaluate(concept, review):
        captured["evaluate_review"] = review
        return captured.get("stub_result", fake_result())

    def _adapt(concept, plan, visual, result, concept_context=None):
        captured["adapt_result"] = result
        captured["adapt_concept_context"] = concept_context
        return captured.get("stub_decision", fake_decision())

    def _video(lesson, learner_id=None):
        captured["video_calls"] = captured.get("video_calls", 0) + 1
        captured["video_lesson"] = lesson
        return LessonVideo(
            job_id="stub-video", status="ready",
            video_url="/videos/stub-video.mp4", duration_seconds=4.0,
        )

    orchestrator.request_lesson_video = _video
    orchestrator.analyze_concept = _analyze
    orchestrator.create_concept_explanation = _explain
    orchestrator.create_learning_plan = _plan
    orchestrator.create_visual_lesson = _visual
    orchestrator.create_assessment = _assessment
    orchestrator.evaluate_assessment = _evaluate
    orchestrator.decide_adaptation = _adapt


def respond(learner_id, session, answers=None, picked="A"):
    """Submit the whole assessment through the real orchestrator path.

    Every question is answered unless `answers` says otherwise, because
    an unanswered question deliberately checks nothing — leaving them
    blank would quietly disable misconception resolution in every test
    that relies on it.

    Which option is picked rarely matters: the evaluation stub returns
    whatever grade the test set. It matters for the marked review, which
    is computed for real.
    """
    if answers is None:
        answers = [
            SubmittedAnswer(number=question.number, selected_option_id=picked)
            for question in session.assessment.questions
        ]
    return orchestrator.process_assessment_submission(
        learner_id,
        session.concept,
        session.plan,
        session.visual_explanation,
        AssessmentSubmission(
            assessment_id=session.assessment.assessment_id,
            answers=answers,
        ),
    )


def seed_binary_search(learner_id="L001"):
    """Give a learner real Binary Search history via the normal update path."""
    update_learner_from_result(
        learner_id,
        fake_concept("Binary Search"),
        fake_result(0.3, "struggling", ["Does not understand sortedness"]),
        fake_decision(action="re_explain", style="counterexample-driven"),
        explanation_style="visual step-by-step",
    )


# --------------------------------------------------------------------------
# structural guarantee
# --------------------------------------------------------------------------

def test_learner_context_cannot_carry_concept_specific_evidence():
    """The separation is enforced by the type, not by prompt discipline."""
    fields = set(LearnerContext.model_fields)
    for leaky in ("mastery_score", "misconceptions", "attempts",
                  "concept_progress"):
        assert leaky not in fields, f"LearnerContext must not expose {leaky}"


# --------------------------------------------------------------------------
# Test 1 - new learner
# --------------------------------------------------------------------------

def test_new_learner_gets_a_lesson_but_no_fake_mastery():
    reset()
    install_stubs("Heap")

    session = orchestrator.build_learning_session("L001", "Explain heaps")

    learner = learner_model.get_or_create_learner("L001")
    assert learner.learner_id == "L001"
    assert learner.concept_progress == {}, "requesting a lesson is not evidence"
    assert learner.learning_history == []
    assert learner.current_level == "beginner"

    assert session.concept.concept == "Heap"
    assert session.assessment.questions

    ctx = captured["plan_context"]
    assert ctx is not None, "planner should always receive a context object"
    assert ctx.has_prior_experience() is False
    assert ctx.concepts_studied == []


# --------------------------------------------------------------------------
# Test 2 - existing learner, NEW concept
# --------------------------------------------------------------------------

def test_existing_learner_new_concept_keeps_progress_separate():
    reset()
    seed_binary_search("L001")
    install_stubs("Heap")

    before = learner_model.get_or_create_learner("L001").concept_progress[
        "binary_search"
    ].model_copy(deep=True)

    orchestrator.build_learning_session("L001", "Explain heaps")

    learner = learner_model.get_or_create_learner("L001")

    # Binary Search untouched
    after = learner.concept_progress["binary_search"]
    assert after == before, "Binary Search progress must not change"
    assert after.mastery_score == 0.3
    assert after.attempts == 1

    # Heap gained no progress merely by being requested
    assert "heap" not in learner.concept_progress
    assert len(learner.learning_history) == 1

    # general context WAS available to planning
    ctx = captured["plan_context"]
    assert ctx.has_prior_experience() is True
    assert ctx.concepts_studied == ["Binary Search"]
    assert "visual step-by-step" in ctx.explanation_styles_used
    assert "visual step-by-step" in ctx.styles_that_led_to_struggling

    # and it carried no concept-specific evidence
    dumped = ctx.model_dump_json()
    assert "0.3" not in dumped
    assert "sortedness" not in dumped, "misconceptions must not leak to Heap"


# --------------------------------------------------------------------------
# Test 3 - existing learner, SAME concept
# --------------------------------------------------------------------------

def test_requesting_the_same_concept_again_overwrites_nothing():
    reset()
    seed_binary_search("L001")
    install_stubs("Binary Search")

    orchestrator.build_learning_session("L001", "Explain binary search")

    progress = learner_model.get_or_create_learner("L001").concept_progress[
        "binary_search"
    ]
    assert progress.mastery_score == 0.3, "mastery must survive a re-request"
    assert progress.attempts == 1, "requesting a lesson is not an attempt"
    assert [m.misconception for m in progress.misconceptions] == [
        "Does not understand sortedness"
    ]

    ctx = captured["plan_context"]
    assert ctx.has_prior_experience() is True
    assert ctx.concepts_studied == ["Binary Search"]


# --------------------------------------------------------------------------
# Test 4 - learner isolation
# --------------------------------------------------------------------------

def test_one_learners_context_never_reaches_another():
    reset()
    seed_binary_search("L001")
    install_stubs("Heap")

    orchestrator.build_learning_session("L002", "Explain heaps")

    ctx = captured["plan_context"]
    assert ctx.has_prior_experience() is False
    assert ctx.concepts_studied == []
    assert ctx.explanation_styles_used == []
    assert ctx.styles_that_led_to_struggling == []
    assert ctx.current_level == "beginner"

    # L001 still intact and still separate
    l001 = learner_model.get_or_create_learner("L001")
    assert l001.concept_progress["binary_search"].mastery_score == 0.3
    assert learner_model.get_or_create_learner("L002").concept_progress == {}


# --------------------------------------------------------------------------
# Test 5 - the existing adaptive flow still works
# --------------------------------------------------------------------------

def test_adaptive_respond_flow_is_unbroken():
    reset()
    install_stubs("Binary Search")

    session = orchestrator.build_learning_session("L001", "Explain binary search")

    captured["stub_result"] = fake_result(
        0.3, "struggling", ["Does not understand sortedness"]
    )
    captured["stub_decision"] = fake_decision(
        action="re_explain", style="counterexample-driven"
    )

    outcome = respond("L001", session)

    assert outcome.result.score == 0.3
    assert outcome.decision.action == "re_explain"
    assert outcome.next_visual_explanation is not None, "re_explain must re-teach"
    assert captured["visual_style"] == "counterexample-driven"

    progress = outcome.learner.concept_progress["binary_search"]
    assert progress.attempts == 1
    assert progress.mastery_score == 0.3
    assert [m.misconception for m in progress.misconceptions] == [
        "Does not understand sortedness"
    ]
    assert len(outcome.learner.learning_history) == 1


def test_mastered_branch_is_challenged_not_re_explained():
    """increase_difficulty now produces a harder lesson, not nothing.

    Renamed and re-pointed: this previously asserted that mastery
    produced no explanation at all, which was the gap rather than the
    intent. The intent — never re-teach a learner as though they
    struggled — is now asserted directly, against the framing the visual
    agent is given.
    """
    reset()
    install_stubs("Binary Search")
    session = orchestrator.build_learning_session("L001", "Explain binary search")

    captured["stub_result"] = fake_result(1.0, "mastered")
    captured["stub_decision"] = fake_decision(
        action="increase_difficulty", difficulty="intermediate"
    )

    outcome = respond("L001", session)

    assert outcome.decision.action == "increase_difficulty"
    assert outcome.next_visual_explanation is not None
    assert captured["visual_action"] == "increase_difficulty", (
        "the visual agent must be told this is a challenge, not a re-teach"
    )
    assert captured["visual_difficulty"] == "intermediate"
    assert captured["visual_target"] is None
    assert outcome.learner.current_level == "intermediate"


# --------------------------------------------------------------------------
# context building details
# --------------------------------------------------------------------------

def test_context_separates_styles_that_worked_from_styles_that_did_not():
    reset()
    update_learner_from_result(
        "L001", fake_concept("Binary Search"), fake_result(0.2, "struggling"),
        fake_decision(), explanation_style="dense prose",
    )
    update_learner_from_result(
        "L001", fake_concept("Heap"), fake_result(1.0, "mastered"),
        fake_decision(action="move_to_next"), explanation_style="diagram-driven",
    )

    ctx = build_learner_context("L001")
    assert ctx.styles_that_led_to_struggling == ["dense prose"]
    assert ctx.styles_that_led_to_mastery == ["diagram-driven"]
    assert ctx.concepts_studied == ["Binary Search", "Heap"]


def test_building_context_for_an_unknown_learner_creates_an_empty_profile():
    reset()
    ctx = build_learner_context("L999")

    assert ctx.current_level == "beginner"
    assert ctx.has_prior_experience() is False

    learner = learner_model.get_or_create_learner("L999")
    assert learner.concept_progress == {}
    assert learner.learning_history == []


# --------------------------------------------------------------------------
# same-concept resumption
# --------------------------------------------------------------------------

def seed_heap(learner_id="L001"):
    update_learner_from_result(
        learner_id,
        fake_concept("Heap"),
        fake_result(0.9, "mastered", ["Confuses sift-down with sift-up"]),
        fake_decision(action="move_to_next", style="diagram-driven"),
        explanation_style="tree-diagram walkthrough",
    )


def test_resumed_concept_receives_its_own_previous_evidence():
    """Test 1 — the planner gets this concept's prior evidence."""
    reset()
    seed_binary_search("L001")
    install_stubs("Binary Search")

    orchestrator.build_learning_session("L001", "Explain binary search again")

    ctx = captured["plan_concept_context"]
    assert ctx is not None, "a previously studied concept must supply context"
    assert ctx.concept == "Binary Search"
    assert ctx.previous_mastery_score == 0.3
    assert ctx.previous_attempts == 1
    assert ctx.previous_understanding == "struggling"
    assert ctx.active_misconceptions == ["Does not understand sortedness"]
    assert ctx.resolved_misconceptions == []
    assert "visual step-by-step" in ctx.previous_explanation_strategies
    assert ctx.previous_adaptation_actions == ["re_explain"]

    # general context is still supplied alongside it
    assert captured["plan_context"].has_prior_experience() is True


def test_resumed_concept_context_excludes_other_concepts():
    """Test 2 — Heap evidence must not appear in a Binary Search lesson."""
    reset()
    seed_binary_search("L001")
    seed_heap("L001")
    install_stubs("Binary Search")

    orchestrator.build_learning_session("L001", "Explain binary search again")

    ctx = captured["plan_concept_context"]
    dumped = ctx.model_dump_json()

    assert ctx.concept == "Binary Search"
    assert ctx.previous_mastery_score == 0.3
    assert "0.9" not in dumped, "Heap mastery must not leak in"
    assert "sift" not in dumped.lower(), "Heap misconception must not leak in"
    assert "tree-diagram" not in dumped, "Heap strategy must not leak in"
    assert ctx.previous_adaptation_actions == ["re_explain"]


def test_new_concept_receives_no_concept_specific_context():
    """Test 3 — the critical one: Heap gets general context only."""
    reset()
    seed_binary_search("L001")
    install_stubs("Heap")

    orchestrator.build_learning_session("L001", "Explain heaps")

    assert captured["plan_concept_context"] is None, (
        "a concept never attempted must supply no concept context"
    )
    assert captured["plan_context"].has_prior_experience() is True


def test_resuming_a_concept_creates_no_new_evidence():
    """Test 4 — /learn on a known concept must not fabricate an attempt."""
    reset()
    seed_binary_search("L001")
    install_stubs("Binary Search")

    before = learner_model.get_or_create_learner("L001").model_copy(deep=True)

    orchestrator.build_learning_session("L001", "Explain binary search again")

    after = learner_model.get_or_create_learner("L001")
    assert after == before, "requesting a lesson must change nothing"
    assert after.concept_progress["binary_search"].attempts == 1
    assert after.concept_progress["binary_search"].mastery_score == 0.3
    assert len(after.learning_history) == 1


def test_assessing_a_resumed_concept_updates_the_same_progress():
    """Test 5 — attempts 1->2, mastery 0.3->0.8, no duplicate entry."""
    reset()
    seed_binary_search("L001")
    install_stubs("Binary Search")

    session = orchestrator.build_learning_session("L001", "Explain binary search")

    captured["stub_result"] = fake_result(0.8, "mastered")
    captured["stub_decision"] = fake_decision(
        action="increase_difficulty", difficulty="intermediate"
    )
    outcome = respond("L001", session)

    keys = list(outcome.learner.concept_progress)
    assert keys == ["binary_search"], f"expected one entry, got {keys}"

    progress = outcome.learner.concept_progress["binary_search"]
    assert progress.attempts == 2
    # blended, not replaced: 0.6*0.8 + 0.4*0.3
    assert progress.mastery_score == 0.6
    assert len(outcome.learner.learning_history) == 2


def test_other_concepts_untouched_after_resumption():
    """Test 6 — Heap stays at exactly 0.9 while Binary Search moves."""
    reset()
    seed_binary_search("L001")
    seed_heap("L001")
    install_stubs("Binary Search")

    heap_before = learner_model.get_or_create_learner("L001").concept_progress[
        "heap"
    ].model_copy(deep=True)

    session = orchestrator.build_learning_session("L001", "Explain binary search")
    captured["stub_result"] = fake_result(0.8, "mastered")
    captured["stub_decision"] = fake_decision(action="increase_difficulty")
    outcome = respond("L001", session)

    assert outcome.learner.concept_progress["binary_search"].mastery_score == 0.6
    assert outcome.learner.concept_progress["heap"] == heap_before
    assert outcome.learner.concept_progress["heap"].mastery_score == 0.9


def test_previous_evidence_is_framed_as_historical():
    """Test 7 — no field may read as a plain statement of current fact.

    Two acceptable framings: a `previous_` prefix for point-in-time
    evidence, or an explicit evidence-status label (active / resolved)
    which says what the evidence supports rather than asserting truth.
    An unqualified name like `misconceptions` is neither, and would
    invite every reader to treat it as the learner's present state.
    """
    reset()
    seed_binary_search("L001")

    ctx = learner_model.build_concept_context("L001", "binary_search")
    fields = set(ConceptLearningContext.model_fields)

    status_labelled = {"active_misconceptions", "resolved_misconceptions"}
    evidence_fields = fields - {"concept", "concept_id"}
    assert evidence_fields, "context should carry evidence"
    for name in evidence_fields:
        assert name.startswith("previous_") or name in status_labelled, (
            f"{name} should be named as historical evidence or carry an "
            "explicit evidence status, not read as current state"
        )

    for name in ("mastery_score", "misconceptions", "attempts", "understanding"):
        assert name not in fields, (
            f"an unqualified {name!r} field would read as current truth"
        )

    active = ConceptLearningContext.model_fields["active_misconceptions"]
    resolved = ConceptLearningContext.model_fields["resolved_misconceptions"]
    assert "not proof the learner holds them now" in active.description
    assert "not current learning gaps" in resolved.description
    assert ctx.previous_mastery_score == 0.3


def test_planner_refuses_another_concepts_evidence():
    """The guard: one concept's evidence must never teach another."""
    reset()
    seed_binary_search("L001")
    binary_ctx = learner_model.build_concept_context("L001", "binary_search")

    try:
        create_learning_plan(fake_concept("Heap"), concept_context=binary_ctx)
    except ValueError as exc:
        assert "binary_search" in str(exc) and "heap" in str(exc)
    else:
        raise AssertionError("planner must reject a mismatched concept context")


# --------------------------------------------------------------------------
# canonical concept identity
# --------------------------------------------------------------------------

def test_concept_id_is_derived_deterministically():
    """Test 1 — 'Binary Search' -> 'binary_search'."""
    assert concept_id_for("Binary Search") == "binary_search"
    assert fake_concept("Binary Search").concept_id == "binary_search"
    assert fake_concept("Heap").concept_id == "heap"


def test_formatting_variations_share_one_id():
    """Test 2 — casing and spacing must not change identity."""
    variants = ["Binary Search", " binary search ", "Binary   Search",
                "BINARY SEARCH", "\tBinary\nSearch  "]
    ids = {concept_id_for(v) for v in variants}
    assert ids == {"binary_search"}, ids
    assert {fake_concept(v).concept_id for v in variants} == {"binary_search"}


def test_different_concepts_keep_different_ids():
    """Test 3 — normalization must not collapse genuinely distinct names."""
    ids = [
        concept_id_for("Binary Search"),
        concept_id_for("Binary Tree"),
        concept_id_for("Binary Search Tree"),
        concept_id_for("Heap"),
    ]
    assert len(set(ids)) == len(ids), ids
    assert ids == ["binary_search", "binary_tree", "binary_search_tree", "heap"]


def test_concept_id_cannot_be_forged_by_a_client():
    """The id is computed, so a sent value cannot contradict the name."""
    forged = ConceptAnalysis.model_validate({
        "concept": "Binary Search",
        "concept_id": "heap",
        "difficulty": "beginner",
        "prerequisites": [],
        "subtopics": [],
        "learning_objective": "x",
    })
    assert forged.concept_id == "binary_search"


def test_concept_id_is_not_requested_from_gemini():
    """Gemini must never be asked to invent the identity."""
    schema = ConceptAnalysis.model_json_schema(mode="validation")
    assert "concept_id" not in schema["properties"]
    assert "concept" in schema["properties"]


def test_resuming_by_display_name_finds_the_existing_history():
    """Test 4 — history stored under the id is found again."""
    reset()
    seed_binary_search("L001")
    install_stubs("Binary Search")

    orchestrator.build_learning_session("L001", "Explain binary search")

    ctx = captured["plan_concept_context"]
    assert ctx is not None
    assert ctx.concept_id == "binary_search"
    assert ctx.concept == "Binary Search"
    assert ctx.previous_attempts == 1
    assert ctx.previous_mastery_score == 0.3
    assert ctx.active_misconceptions == ["Does not understand sortedness"]


def test_equivalent_formatting_does_not_fork_history():
    """Test 5 — a differently-spelled name updates the same record."""
    reset()
    seed_binary_search("L001")

    # the agent returns the name spelled differently this time
    update_learner_from_result(
        "L001", fake_concept("  binary   SEARCH  "),
        fake_result(0.7, "partial"), fake_decision(),
        explanation_style="visual step-by-step",
    )

    learner = learner_model.get_or_create_learner("L001")
    assert list(learner.concept_progress) == ["binary_search"], (
        f"identity must not fork: {list(learner.concept_progress)}"
    )
    progress = learner.concept_progress["binary_search"]
    assert progress.attempts == 2
    # blended: 0.6*0.7 + 0.4*0.3
    assert progress.mastery_score == 0.54
    assert progress.concept == "Binary Search", (
        "the first display name should be kept"
    )
    assert [h.concept_id for h in learner.learning_history] == [
        "binary_search", "binary_search"
    ]


def test_learn_uses_the_canonical_id_for_lookup():
    """Test 8 — /learn resolves history through the id, not the name."""
    reset()
    seed_binary_search("L001")
    install_stubs("  BINARY   search ")  # agent spells it differently

    orchestrator.build_learning_session("L001", "explain binary search")

    ctx = captured["plan_concept_context"]
    assert ctx is not None, "a formatting variant must still resume history"
    assert ctx.concept_id == "binary_search"
    assert ctx.previous_attempts == 1
    assert captured["assessment_concept_context"].concept_id == "binary_search"


def test_respond_updates_the_same_canonical_concept():
    """Test 10 — the answer lands on the session's concept, not a new one."""
    reset()
    seed_binary_search("L001")
    install_stubs("Binary Search")

    session = orchestrator.build_learning_session("L001", "Explain binary search")
    assert session.concept.concept_id == "binary_search"

    captured["stub_result"] = fake_result(0.8, "mastered")
    captured["stub_decision"] = fake_decision(action="increase_difficulty")
    outcome = respond("L001", session)

    assert list(outcome.learner.concept_progress) == ["binary_search"]
    assert outcome.learner.concept_progress["binary_search"].attempts == 2
    assert [h.concept_id for h in outcome.learner.learning_history] == [
        "binary_search", "binary_search"
    ]


def test_misconceptions_stay_attached_to_their_concept_id():
    """Test 7 — misconception records never cross concept boundaries."""
    reset()
    answer_attempt(concept="Binary Search", demonstrated=[SORTEDNESS])
    answer_attempt(concept="Heap", demonstrated=["Confuses heap with sorted array"])

    progress = learner_model.get_or_create_learner("L001").concept_progress
    assert set(progress) == {"binary_search", "heap"}
    assert [m.misconception for m in progress["binary_search"].misconceptions] == [
        SORTEDNESS
    ]
    assert [m.misconception for m in progress["heap"].misconceptions] == [
        "Confuses heap with sorted array"
    ]

    binary = learner_model.build_concept_context("L001", "binary_search")
    heap = learner_model.build_concept_context("L001", "heap")
    assert SORTEDNESS not in heap.active_misconceptions
    assert "Confuses heap with sorted array" not in binary.active_misconceptions


# --------------------------------------------------------------------------
# assessment receives concept context, closing the verification loop
# --------------------------------------------------------------------------

def test_assessment_gets_no_concept_context_for_a_new_concept():
    """Test 1 — Heap is new, so nothing from Binary Search reaches it."""
    reset()
    seed_binary_search("L001")
    install_stubs("Heap")

    orchestrator.build_learning_session("L001", "Explain heaps")

    assert captured["assessment_concept_context"] is None
    assert captured["assessment_concept"].concept == "Heap"


def test_assessment_gets_concept_context_for_a_resumed_concept():
    """Test 2 — the historical misconception reaches the assessment."""
    reset()
    seed_binary_search("L001")
    install_stubs("Binary Search")

    orchestrator.build_learning_session("L001", "Explain binary search again")

    ctx = captured["assessment_concept_context"]
    assert ctx is not None, "a resumed concept must supply assessment context"
    assert ctx.concept == "Binary Search"
    assert ctx.active_misconceptions == ["Does not understand sortedness"]
    assert ctx.resolved_misconceptions == []
    assert ctx.previous_understanding == "struggling"

    # planner and assessment are given the same evidence
    assert ctx == captured["plan_concept_context"]


def test_assessment_context_carries_no_other_concepts_evidence():
    """Test 3 — Heap evidence must not reach a Binary Search assessment."""
    reset()
    seed_binary_search("L001")
    seed_heap("L001")
    install_stubs("Binary Search")

    orchestrator.build_learning_session("L001", "Explain binary search")

    dumped = captured["assessment_concept_context"].model_dump_json()
    assert "sortedness" in dumped
    assert "0.9" not in dumped, "Heap mastery must not reach the assessment"
    assert "sift" not in dumped.lower(), "Heap misconception must not reach it"


def test_assessment_prompt_frames_misconceptions_as_historical():
    """Test 4 — the built prompt separates past evidence from present state.

    Builds the real prompt by intercepting the Gemini call, so no request
    is made. Checks the distinction is stated, not exact phrasing.
    """
    reset()
    seed_binary_search("L001")
    ctx = learner_model.build_concept_context("L001", "binary_search")

    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent["prompt"] = prompt
        sent["system_instruction"] = system_instruction
        return fake_assessment()

    original = assessment_agent.generate_structured
    assessment_agent.generate_structured = _capture
    try:
        assessment_agent.create_assessment(
            fake_concept("Binary Search"), fake_plan(), fake_visual(),
            concept_context=ctx,
        )
        with_context = sent["prompt"]

        assessment_agent.create_assessment(
            fake_concept("Binary Search"), fake_plan(), fake_visual()
        )
        without_context = sent["prompt"]
    finally:
        assessment_agent.generate_structured = original

    lowered = with_context.lower()
    assert "historical" in lowered
    assert "not what the learner understands now" in lowered
    assert "resolved" in lowered
    assert "never imply" in lowered or "still wrong" in lowered
    assert "Does not understand sortedness" in with_context

    # a new concept is assessed exactly as before
    assert "sortedness" not in without_context
    assert "RESUMED-CONCEPT" not in without_context
    assert sent["system_instruction"] == (
        assessment_agent.GENERATE_SYSTEM_INSTRUCTION
    ), "the system instruction must be unchanged in both cases"


def test_assessment_refuses_another_concepts_evidence():
    """The shared guard applies to the assessment agent too."""
    reset()
    seed_binary_search("L001")
    binary_ctx = learner_model.build_concept_context("L001", "binary_search")

    try:
        assessment_agent.create_assessment(
            fake_concept("Heap"), fake_plan(), fake_visual(),
            concept_context=binary_ctx,
        )
    except ValueError as exc:
        assert "binary_search" in str(exc) and "heap" in str(exc)
    else:
        raise AssertionError("assessment must reject a mismatched context")


def test_learn_stays_side_effect_free_for_a_resumed_concept():
    """Test 5 — generating an assessment must not record evidence."""
    reset()
    seed_binary_search("L001")
    install_stubs("Binary Search")

    before = learner_model.get_or_create_learner("L001").model_copy(deep=True)

    orchestrator.build_learning_session("L001", "Explain binary search again")

    after = learner_model.get_or_create_learner("L001")
    assert after == before, "/learn must not touch learner evidence"
    assert after.concept_progress["binary_search"].attempts == 1
    assert after.concept_progress["binary_search"].mastery_score == 0.3
    assert [
        m.misconception
        for m in after.concept_progress["binary_search"].misconceptions
    ] == ["Does not understand sortedness"]
    assert len(after.learning_history) == 1
    assert after.current_level == "beginner"


def test_respond_still_records_evidence_after_a_resumed_lesson():
    """Test 6 — the update path is unaffected by the assessment change."""
    reset()
    seed_binary_search("L001")
    install_stubs("Binary Search")

    session = orchestrator.build_learning_session("L001", "Explain binary search")
    captured["stub_result"] = fake_result(0.8, "mastered")
    captured["stub_decision"] = fake_decision(
        action="increase_difficulty", difficulty="intermediate"
    )
    outcome = respond("L001", session)

    progress = outcome.learner.concept_progress["binary_search"]
    assert progress.attempts == 2
    # blended, not replaced: 0.6*0.8 + 0.4*0.3
    assert progress.mastery_score == 0.6
    assert len(outcome.learner.learning_history) == 2
    assert list(outcome.learner.concept_progress) == ["binary_search"]


# --------------------------------------------------------------------------
# misconception resolution tracking
# --------------------------------------------------------------------------

SORTEDNESS = "Does not understand sortedness"
SORTEDNESS_LONG = (
    "Previously struggled to understand why sorted ordering is required"
)


def record_for(learner_id, concept, text):
    progress = learner_model.get_or_create_learner(
        learner_id
    ).concept_progress[concept_id_for(concept)]
    for record in progress.misconceptions:
        if record.misconception == text:
            return record
    return None


def answer_attempt(learner_id="L001", concept="Binary Search",
                   demonstrated=(), checked=None, score=0.3,
                   understanding="struggling"):
    """One evaluated attempt, straight through the real update path."""
    return update_learner_from_result(
        learner_id, fake_concept(concept),
        fake_result(score, understanding, demonstrated),
        fake_decision(), explanation_style="visual step-by-step",
        checked_misconceptions=[checked] if checked else [],
    )


def test_a_new_misconception_is_recorded_active():
    reset()
    answer_attempt(demonstrated=[SORTEDNESS])

    record = record_for("L001", "Binary Search", SORTEDNESS)
    assert record is not None
    assert record.status == "active"
    assert record.first_observed_attempt == 1
    assert record.last_checked_attempt is None


def test_repeating_a_misconception_does_not_duplicate_it():
    reset()
    answer_attempt(demonstrated=[SORTEDNESS])
    answer_attempt(demonstrated=["  does not UNDERSTAND   sortedness "])

    progress = learner_model.get_or_create_learner(
        "L001"
    ).concept_progress["binary_search"]
    assert len(progress.misconceptions) == 1, progress.misconceptions
    assert progress.misconceptions[0].misconception == SORTEDNESS
    assert progress.misconceptions[0].first_observed_attempt == 1


def test_checked_and_still_demonstrated_stays_active():
    reset()
    answer_attempt(demonstrated=[SORTEDNESS])
    answer_attempt(demonstrated=[SORTEDNESS], checked=SORTEDNESS)

    record = record_for("L001", "Binary Search", SORTEDNESS)
    assert record.status == "active"
    assert record.last_checked_attempt == 2


def test_checked_and_no_longer_demonstrated_becomes_resolved():
    reset()
    answer_attempt(demonstrated=[SORTEDNESS])
    answer_attempt(demonstrated=[], checked=SORTEDNESS, score=0.9,
                   understanding="mastered")

    record = record_for("L001", "Binary Search", SORTEDNESS)
    assert record.status == "resolved"
    assert record.last_checked_attempt == 2
    assert record.first_observed_attempt == 1, "history must be preserved"


def test_absence_without_a_check_changes_nothing():
    """The critical rule: silence is not evidence of resolution."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS])
    answer_attempt(demonstrated=[], checked=None, score=0.9,
                   understanding="mastered")

    record = record_for("L001", "Binary Search", SORTEDNESS)
    assert record.status == "active", (
        "a misconception nobody asked about must not be marked resolved"
    )
    assert record.last_checked_attempt is None


def test_an_unmatched_target_resolves_nothing():
    """A paraphrased target must not silently resolve a record."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS])
    answer_attempt(demonstrated=[], checked="thinks sorting is optional",
                   score=0.9, understanding="mastered")

    record = record_for("L001", "Binary Search", SORTEDNESS)
    assert record.status == "active"
    assert record.last_checked_attempt is None


def test_a_resolved_misconception_can_reopen():
    reset()
    answer_attempt(demonstrated=[SORTEDNESS])
    answer_attempt(demonstrated=[], checked=SORTEDNESS, score=0.9,
                   understanding="mastered")
    assert record_for("L001", "Binary Search", SORTEDNESS).status == "resolved"

    answer_attempt(demonstrated=[SORTEDNESS], score=0.2)

    record = record_for("L001", "Binary Search", SORTEDNESS)
    assert record.status == "active", "re-demonstrated evidence must reopen it"
    assert record.first_observed_attempt == 1
    progress = learner_model.get_or_create_learner(
        "L001"
    ).concept_progress["binary_search"]
    assert len(progress.misconceptions) == 1, "reopening must not duplicate"


def test_context_separates_active_from_resolved():
    reset()
    answer_attempt(demonstrated=[SORTEDNESS, "Confuses midpoint with median"])
    answer_attempt(demonstrated=["Confuses midpoint with median"],
                   checked=SORTEDNESS, score=0.6, understanding="partial")

    ctx = learner_model.build_concept_context("L001", "binary_search")
    assert ctx.active_misconceptions == ["Confuses midpoint with median"]
    assert ctx.resolved_misconceptions == [SORTEDNESS]


def test_misconception_state_is_isolated_per_concept():
    reset()
    answer_attempt(concept="Binary Search", demonstrated=[SORTEDNESS])
    answer_attempt(concept="Heap", demonstrated=["Confuses heap with sorted array"])

    # resolve the Binary Search one only
    answer_attempt(concept="Binary Search", demonstrated=[],
                   checked=SORTEDNESS, score=0.9, understanding="mastered")

    binary = learner_model.build_concept_context("L001", "binary_search")
    heap = learner_model.build_concept_context("L001", "heap")

    assert binary.resolved_misconceptions == [SORTEDNESS]
    assert binary.active_misconceptions == []
    assert heap.active_misconceptions == ["Confuses heap with sorted array"]
    assert heap.resolved_misconceptions == []


def test_respond_flow_records_the_questions_misconception_target():
    """End to end through the orchestrator: the target drives resolution."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS])
    install_stubs("Binary Search")

    # The target now travels with the stored assessment rather than being
    # handed in at submission time — the client never sees it.
    captured["stub_assessment"] = fake_assessment([
        fake_question(
            "Why must the array be sorted before searching?",
            target=SORTEDNESS,
        ),
        fake_question("How is the midpoint chosen?", type="application"),
    ])
    session = orchestrator.build_learning_session("L001", "Explain binary search")

    captured["stub_result"] = fake_result(0.9, "mastered")
    captured["stub_decision"] = fake_decision(action="increase_difficulty")

    outcome = respond("L001", session)

    records = outcome.learner.concept_progress["binary_search"].misconceptions
    assert len(records) == 1
    assert records[0].status == "resolved"
    assert records[0].last_checked_attempt == 2


def test_respond_without_a_target_leaves_state_alone():
    reset()
    answer_attempt(demonstrated=[SORTEDNESS])
    install_stubs("Binary Search")

    session = orchestrator.build_learning_session("L001", "Explain binary search")
    captured["stub_result"] = fake_result(0.9, "mastered")
    captured["stub_decision"] = fake_decision(action="increase_difficulty")

    outcome = respond("L001", session)

    records = outcome.learner.concept_progress["binary_search"].misconceptions
    assert records[0].status == "active", (
        "an untargeted question must not resolve anything"
    )


def test_grading_prompt_hides_the_misconception_target():
    """The grader must not be told what to look for.

    Structurally guaranteed now rather than remembered: the grader is
    handed the marked review, and QuestionOutcome has no
    misconception_target field for one to leak through.
    """
    reset()
    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent["prompt"] = prompt
        return AssessmentJudgement(
            understanding="mastered", misconceptions=[], feedback="Good."
        )

    assessment = fake_assessment([
        fake_question("Why must the array be sorted?", target=SORTEDNESS),
        fake_question("How is the midpoint chosen?", type="application"),
    ])
    review = grade_submission(
        assessment,
        AssessmentSubmission(
            assessment_id="t",
            answers=[SubmittedAnswer(number=1, selected_option_id="A")],
        ),
    )

    original = assessment_agent.generate_structured
    assessment_agent.generate_structured = _capture
    try:
        assessment_agent.evaluate_assessment(
            fake_concept("Binary Search"), review
        )
    finally:
        assessment_agent.generate_structured = original

    assert "Why must the array be sorted?" in sent["prompt"]
    assert SORTEDNESS not in sent["prompt"], (
        "priming the grader would destroy the resolution signal"
    )
    assert "misconception_target" not in sent["prompt"]
    assert "misconception_target" not in review.model_dump_json(), (
        "the review is shown to the learner; the target must not be in it"
    )


def test_assessment_prompt_lists_only_active_misconceptions():
    reset()
    answer_attempt(demonstrated=[SORTEDNESS, "Confuses midpoint with median"])
    answer_attempt(demonstrated=["Confuses midpoint with median"],
                   checked=SORTEDNESS, score=0.6, understanding="partial")
    ctx = learner_model.build_concept_context("L001", "binary_search")

    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent["prompt"] = prompt
        return fake_assessment()

    original = assessment_agent.generate_structured
    assessment_agent.generate_structured = _capture
    try:
        assessment_agent.create_assessment(
            fake_concept("Binary Search"), fake_plan(), fake_visual(),
            concept_context=ctx,
        )
    finally:
        assessment_agent.generate_structured = original

    assert "Confuses midpoint with median" in sent["prompt"]
    assert SORTEDNESS not in sent["prompt"], (
        "a resolved misconception is not a current gap to probe"
    )
    assert "copied EXACTLY" in sent["prompt"]


# --------------------------------------------------------------------------
# PART A - concept_id must not reach Gemini
# --------------------------------------------------------------------------

def planner_prompt(concept="Binary Search", **kwargs):
    """Capture the prompt the planner would send, without sending it."""
    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent["prompt"] = prompt
        return fake_plan()

    original = planner_agent.generate_structured
    planner_agent.generate_structured = _capture
    try:
        planner_agent.create_learning_plan(fake_concept(concept), **kwargs)
    finally:
        planner_agent.generate_structured = original
    return sent["prompt"]


def assessment_prompt(**kwargs):
    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent["prompt"] = prompt
        return fake_assessment()

    original = assessment_agent.generate_structured
    assessment_agent.generate_structured = _capture
    try:
        assessment_agent.create_assessment(
            fake_concept("Binary Search"), fake_plan(), fake_visual(), **kwargs
        )
    finally:
        assessment_agent.generate_structured = original
    return sent["prompt"]


def test_planner_prompt_omits_the_internal_concept_id():
    """Test A — the planner gets the readable name, not the storage key."""
    prompt = planner_prompt()
    assert "Binary Search" in prompt
    assert "binary_search" not in prompt
    assert "concept_id" not in prompt


def test_assessment_prompt_omits_the_internal_concept_id():
    """Test B — same boundary for the assessment agent."""
    prompt = assessment_prompt()
    assert "Binary Search" in prompt
    assert "binary_search" not in prompt
    assert "concept_id" not in prompt


def test_every_agent_that_sends_a_concept_omits_its_id():
    """The boundary holds for all five prompt sites, not just two."""
    concept = fake_concept("Binary Search")
    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent.setdefault("prompts", []).append(prompt)
        return sent["value"]

    cases = [
        (planner_agent, fake_plan(),
         lambda: planner_agent.create_learning_plan(concept)),
        (visual_agent, fake_lesson(),
         lambda: visual_agent.create_visual_explanation(concept, fake_plan())),
        (assessment_agent, fake_assessment(),
         lambda: assessment_agent.create_assessment(
             concept, fake_plan(), fake_visual())),
        (assessment_agent,
         AssessmentJudgement(understanding="partial", misconceptions=[],
                             feedback="ok"),
         lambda: assessment_agent.evaluate_assessment(
             concept, plain_review())),
        (explanation_agent, fake_explanation("Binary Search"),
         lambda: explanation_agent.create_concept_explanation(concept)),
        (adaptation_agent, fake_decision(),
         lambda: adaptation_agent.decide_adaptation(
             concept, fake_plan(), fake_visual(), fake_result())),
    ]
    for module, value, call in cases:
        sent["value"] = value
        original = module.generate_structured
        module.generate_structured = _capture
        try:
            call()
        finally:
            module.generate_structured = original

    assert len(sent["prompts"]) == 6
    for prompt in sent["prompts"]:
        assert "Binary Search" in prompt
        assert "binary_search" not in prompt, prompt[:200]
        assert "concept_id" not in prompt


def test_for_prompt_keeps_the_teaching_fields():
    """Excluding the id must not strip anything an agent needs."""
    rendered = fake_concept("Binary Search").for_prompt()
    for field in ("concept", "difficulty", "prerequisites", "subtopics",
                  "learning_objective"):
        assert f'"{field}"' in rendered, field
    assert "concept_id" not in rendered


def test_concept_id_is_still_on_the_model():
    """The boundary is about prompts; the field itself stays."""
    concept = fake_concept("Binary Search")
    assert concept.concept_id == "binary_search"
    assert "concept_id" in concept.model_dump_json()


# --------------------------------------------------------------------------
# PART B - mastery as accumulated evidence
# --------------------------------------------------------------------------

def mastery_after(scores, learner_id="M001", concept="Binary Search"):
    """Apply a series of scores and return the resulting mastery."""
    for score in scores:
        update_learner_from_result(
            learner_id, fake_concept(concept),
            fake_result(score, "partial"), fake_decision(),
            explanation_style="visual step-by-step",
        )
    return learner_model.get_or_create_learner(
        learner_id
    ).concept_progress[concept_id_for(concept)].mastery_score


def test_first_attempt_sets_mastery_to_the_score():
    """Test 1 — no prior evidence, so nothing to blend with."""
    reset()
    assert mastery_after([0.60]) == 0.60


def test_no_evidence_means_no_progress_not_half_mastery():
    """A concept never attempted has no record at all."""
    reset()
    learner = learner_model.get_or_create_learner("M001")
    assert learner.concept_progress == {}
    assert learner_model.build_concept_context("M001", "binary_search") is None


def test_improvement_blends_toward_the_new_score():
    """Test 2 — 0.6*0.90 + 0.4*0.40 = 0.70."""
    reset()
    assert mastery_after([0.40, 0.90]) == 0.70


def test_regression_pulls_mastery_down_without_erasing_history():
    """Test 3 — 0.6*0.30 + 0.4*0.90 = 0.54, not 0.30."""
    reset()
    assert mastery_after([0.90, 0.30]) == 0.54


def test_repeated_strong_performance_climbs_gradually():
    """Test 4 — approaches the demonstrated level over attempts."""
    reset()
    steps = []
    for score in [0.20, 0.90, 0.90, 0.90]:
        update_learner_from_result(
            "M002", fake_concept("Binary Search"),
            fake_result(score, "mastered"), fake_decision(),
            explanation_style="visual step-by-step",
        )
        steps.append(
            learner_model.get_or_create_learner("M002")
            .concept_progress["binary_search"].mastery_score
        )
    assert steps == [0.2, 0.62, 0.788, 0.8552]
    assert steps == sorted(steps), "each strong attempt should raise mastery"
    assert steps[-1] < 0.90, "it approaches the score rather than jumping to it"


def test_repeated_weak_performance_falls_gradually():
    """Test 5 — the mirror case."""
    reset()
    steps = []
    for score in [0.90, 0.20, 0.20, 0.20]:
        update_learner_from_result(
            "M003", fake_concept("Binary Search"),
            fake_result(score, "struggling"), fake_decision(),
            explanation_style="visual step-by-step",
        )
        steps.append(
            learner_model.get_or_create_learner("M003")
            .concept_progress["binary_search"].mastery_score
        )
    assert steps == [0.9, 0.48, 0.312, 0.2448]
    assert steps == sorted(steps, reverse=True)
    assert steps[-1] > 0.20


def test_mastery_stays_within_bounds():
    """Test 6 — out-of-range scores cannot push mastery out of 0..1."""
    reset()
    for scores in ([1.7, 1.7, 1.7], [-0.5, -0.5, -0.5], [1.7, -0.5, 2.0]):
        reset()
        value = mastery_after(scores)
        assert 0.0 <= value <= 1.0, (scores, value)
    reset()
    assert mastery_after([1.7, 1.7]) == 1.0
    reset()
    assert mastery_after([-0.5, -0.5]) == 0.0


def test_learning_history_records_mastery_at_each_attempt():
    """Progression is readable without replaying the formula."""
    reset()
    mastery_after([0.30, 0.80, 0.90])
    history = learner_model.get_or_create_learner("M001").learning_history
    assert [h.score for h in history] == [0.30, 0.80, 0.90]
    assert [h.mastery_after_attempt for h in history] == [0.3, 0.6, 0.78]


# --------------------------------------------------------------------------
# PART B - mastery and misconceptions are independent signals
# --------------------------------------------------------------------------

def test_high_score_raises_mastery_and_resolves_a_checked_misconception():
    """Case A — both update, from the same interaction, independently."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS], score=0.3)
    answer_attempt(demonstrated=[], checked=SORTEDNESS, score=0.9,
                   understanding="mastered")

    progress = learner_model.get_or_create_learner(
        "L001"
    ).concept_progress["binary_search"]
    assert progress.mastery_score == 0.66  # 0.6*0.9 + 0.4*0.3
    assert progress.misconceptions[0].status == "resolved"


def test_low_score_lowers_mastery_and_keeps_the_misconception_active():
    """Case B."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS], score=0.9)
    answer_attempt(demonstrated=[SORTEDNESS], checked=SORTEDNESS, score=0.3,
                   understanding="struggling")

    progress = learner_model.get_or_create_learner(
        "L001"
    ).concept_progress["binary_search"]
    assert progress.mastery_score == 0.54
    assert progress.misconceptions[0].status == "active"


def test_high_score_alone_does_not_resolve_an_unchecked_misconception():
    """Case C — the important one: mastery moves, misconception does not."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS], score=0.3)
    answer_attempt(demonstrated=[], checked=None, score=0.8,
                   understanding="mastered")

    progress = learner_model.get_or_create_learner(
        "L001"
    ).concept_progress["binary_search"]
    assert progress.mastery_score == 0.6  # 0.6*0.8 + 0.4*0.3
    assert progress.misconceptions[0].status == "active", (
        "a high score is not verification of a specific misconception"
    )
    assert progress.misconceptions[0].last_checked_attempt is None


def test_resolving_a_misconception_does_not_itself_move_mastery():
    """Mastery follows the score, never the misconception transition."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS], score=0.5)
    answer_attempt(demonstrated=[], checked=SORTEDNESS, score=0.5,
                   understanding="partial")

    progress = learner_model.get_or_create_learner(
        "L001"
    ).concept_progress["binary_search"]
    assert progress.mastery_score == 0.5, "same score twice, so no movement"
    assert progress.misconceptions[0].status == "resolved"


# --------------------------------------------------------------------------
# PART B - resumption and the respond flow
# --------------------------------------------------------------------------

def test_learn_on_a_resumed_concept_reports_but_never_changes_mastery():
    """Test 21 — context shows the real state; /learn writes nothing."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS], score=0.3)
    answer_attempt(demonstrated=[], checked=None, score=0.8)
    before = learner_model.get_or_create_learner("L001").model_copy(deep=True)
    expected = before.concept_progress["binary_search"]
    assert expected.attempts == 2
    assert expected.mastery_score == 0.6

    install_stubs("Binary Search")
    orchestrator.build_learning_session("L001", "Explain binary search again")

    ctx = captured["plan_concept_context"]
    assert ctx.previous_attempts == 2
    assert ctx.previous_mastery_score == 0.6
    assert learner_model.get_or_create_learner("L001") == before, (
        "/learn must not alter mastery, attempts or anything else"
    )


def test_respond_end_to_end_updates_mastery_by_the_formula():
    """Test 22 — attempts 1->2 and mastery 0.40 -> 0.70 via the real flow."""
    reset()
    update_learner_from_result(
        "L001", fake_concept("Binary Search"),
        fake_result(0.40, "partial", [SORTEDNESS]), fake_decision(),
        explanation_style="visual step-by-step",
    )
    install_stubs("Binary Search")
    captured["stub_assessment"] = fake_assessment([
        fake_question("Why must the array be sorted?", target=SORTEDNESS),
        fake_question("What does the midpoint tell you?", type="reasoning"),
    ])
    session = orchestrator.build_learning_session("L001", "Explain binary search")

    captured["stub_result"] = fake_result(0.90, "mastered")
    captured["stub_decision"] = fake_decision(
        action="increase_difficulty", difficulty="intermediate"
    )
    outcome = respond("L001", session)

    progress = outcome.learner.concept_progress["binary_search"]
    assert progress.attempts == 2
    assert progress.mastery_score == 0.70
    assert outcome.result.score == 0.90, "the raw score is not overwritten"

    assert len(outcome.learner.learning_history) == 2
    assert outcome.learner.learning_history[-1].mastery_after_attempt == 0.70
    assert progress.misconceptions[0].status == "resolved"
    assert outcome.decision.action == "increase_difficulty"
    # increase_difficulty now yields a harder lesson rather than nothing
    assert outcome.next_visual_explanation is not None


# --------------------------------------------------------------------------
# evidence-driven planning
# --------------------------------------------------------------------------

def experienced_learner_context():
    return LearnerContext(
        current_level="beginner",
        concepts_studied=["Heap"],
        explanation_styles_used=["visual step-by-step"],
        styles_that_led_to_mastery=[],
        styles_that_led_to_struggling=["visual step-by-step"],
    )


def concept_history(
    mastery=0.30, attempts=2, active=(), resolved=(),
    strategies=("visual step-by-step",), understanding="struggling",
    actions=("re_explain",), concept="Binary Search",
):
    return ConceptLearningContext(
        concept_id=concept_id_for(concept),
        concept=concept,
        previous_mastery_score=mastery,
        previous_attempts=attempts,
        active_misconceptions=list(active),
        resolved_misconceptions=list(resolved),
        previous_explanation_strategies=list(strategies),
        previous_understanding=understanding,
        previous_adaptation_actions=list(actions),
    )


def test_new_concept_prompt_invents_no_concept_history():
    """Tests 1 and 8 — general experience must not become concept history."""
    prompt = planner_prompt(learner_context=experienced_learner_context())

    assert "LEARNER-WIDE CONTEXT" in prompt
    assert "CONCEPT-SPECIFIC HISTORICAL CONTEXT" not in prompt
    assert "HOW TO USE THIS EVIDENCE" not in prompt

    for invented in ("Mastery estimate", "Attempts so far",
                     "not yet disproved", "already tried on this concept",
                     "attempted THIS concept before"):
        assert invented not in prompt, invented

    # and the learner-wide block says it is not concept knowledge
    assert "says nothing about the concept above" in prompt


def test_a_brand_new_learner_gets_no_context_sections_at_all():
    """Backward compatibility: both contexts omitted still plans."""
    bare = planner_prompt()
    assert "LEARNER-WIDE CONTEXT" not in bare
    assert "CONCEPT-SPECIFIC HISTORICAL CONTEXT" not in bare
    assert "Binary Search" in bare


def test_low_mastery_supplies_evidence_and_scaffolding_guidance():
    """Test 2."""
    prompt = planner_prompt(concept_context=concept_history(mastery=0.30,
                                                            attempts=2))
    assert "CONCEPT-SPECIFIC HISTORICAL CONTEXT" in prompt
    assert "0.3" in prompt
    assert "Attempts so far: 2" in prompt
    assert "struggling" in prompt

    assert "HOW TO USE THIS EVIDENCE" in prompt
    assert "smaller steps" in prompt
    assert "concrete examples" in prompt
    assert "prerequisites" in prompt

    # thresholds are presented as heuristics, not measurements
    assert "not validated educational measurements" in prompt


def test_high_mastery_guidance_pushes_toward_challenge():
    prompt = planner_prompt(concept_context=concept_history(
        mastery=0.90, understanding="mastered", actions=("increase_difficulty",)
    ))
    assert "0.9" in prompt
    assert "avoid repeating what they have already demonstrated" in prompt.lower()
    assert "more demanding treatment" in prompt
    assert "Do not skip foundational steps" in prompt


def test_active_misconception_is_supplied_and_targeted():
    """Test 3."""
    prompt = planner_prompt(concept_context=concept_history(
        active=[SORTEDNESS_LONG]
    ))
    assert SORTEDNESS_LONG in prompt
    assert "not yet disproved" in prompt
    assert "confront the underlying idea" in prompt
    assert "Do not assume the learner still holds them" in prompt


def test_resolved_misconception_is_not_framed_as_active():
    """Test 4."""
    prompt = planner_prompt(concept_context=concept_history(
        active=[], resolved=[SORTEDNESS_LONG], understanding="mastered",
    ))
    assert SORTEDNESS_LONG in prompt
    assert "were cleared" in prompt
    assert "history, not current errors" in prompt
    assert "move forward" in prompt

    # the active-misconception instruction must be absent entirely
    assert "not yet disproved" not in prompt
    assert "confront the underlying idea" not in prompt


def test_struggling_strategy_prompts_consideration_of_alternatives():
    """Test 5."""
    prompt = planner_prompt(
        learner_context=experienced_learner_context(),
        concept_context=concept_history(strategies=["visual step-by-step"]),
    )
    assert "Styles they previously struggled with: visual step-by-step" in prompt
    assert "already tried on this concept: visual step-by-step" in prompt
    assert "reason to try a different approach" in prompt


def test_successful_strategy_is_offered_as_a_positive_signal():
    """Test 6 — a style that worked must not be blanket-discouraged."""
    context = LearnerContext(
        current_level="intermediate",
        concepts_studied=["Heap"],
        explanation_styles_used=["concrete examples"],
        styles_that_led_to_mastery=["concrete examples"],
        styles_that_led_to_struggling=[],
    )
    prompt = planner_prompt(
        learner_context=context,
        concept_context=concept_history(strategies=["concrete examples"],
                                        mastery=0.85,
                                        understanding="mastered"),
    )
    assert "Styles that previously led them to mastery: concrete examples" in prompt
    assert "reusing it is" in prompt
    assert "evidence that approach suits this learner" in prompt


def test_planner_prompt_does_not_leak_history_to_the_learner():
    """The plan is learner-facing; recorded history must stay behind it."""
    prompt = planner_prompt(concept_context=concept_history(
        active=[SORTEDNESS_LONG]
    ))
    assert "do not quote the recorded history" in prompt
    assert "what they previously got wrong" in prompt


def test_cross_concept_evidence_never_reaches_another_concepts_plan():
    """Test 7 — Binary Search history must not appear in a Heap plan."""
    reset()
    answer_attempt(concept="Binary Search", demonstrated=[SORTEDNESS], score=0.3)

    learner_ctx = learner_model.build_learner_context("L001")
    heap_ctx = learner_model.build_concept_context("L001", "heap")
    assert heap_ctx is None, "Heap was never attempted"

    prompt = planner_prompt(
        concept="Heap", learner_context=learner_ctx, concept_context=heap_ctx
    )

    assert "CONCEPT-SPECIFIC HISTORICAL CONTEXT" not in prompt
    assert SORTEDNESS not in prompt, "another concept's misconception leaked"
    assert "0.3" not in prompt, "another concept's mastery leaked"
    assert "Heap" in prompt


def test_planner_prompt_keeps_the_concept_id_boundary():
    """Test 9 — teaching fields present, internal id absent."""
    prompt = planner_prompt(
        learner_context=experienced_learner_context(),
        concept_context=concept_history(active=[SORTEDNESS_LONG]),
    )
    assert "binary_search" not in prompt
    assert "concept_id" not in prompt
    for field in ("concept", "difficulty", "prerequisites", "subtopics",
                  "learning_objective"):
        assert f'"{field}"' in prompt, field


def test_two_learner_histories_produce_materially_different_prompts():
    """The anti-fake-personalization test.

    If learner evidence were merely passed around and ignored, a
    struggling learner and a mastering learner would get the same
    planning instructions. They must not.
    """
    struggling = planner_prompt(
        learner_context=LearnerContext(
            current_level="beginner",
            concepts_studied=["Binary Search"],
            explanation_styles_used=["visual step-by-step"],
            styles_that_led_to_mastery=[],
            styles_that_led_to_struggling=["visual step-by-step"],
        ),
        concept_context=concept_history(
            mastery=0.25, attempts=3, active=[SORTEDNESS_LONG],
            strategies=["visual step-by-step"], understanding="struggling",
            actions=["re_explain"],
        ),
    )
    mastering = planner_prompt(
        learner_context=LearnerContext(
            current_level="intermediate",
            concepts_studied=["Binary Search"],
            explanation_styles_used=["visual step-by-step"],
            styles_that_led_to_mastery=["visual step-by-step"],
            styles_that_led_to_struggling=[],
        ),
        concept_context=concept_history(
            mastery=0.90, attempts=1, active=[], resolved=[SORTEDNESS_LONG],
            strategies=["visual step-by-step"], understanding="mastered",
            actions=["increase_difficulty"],
        ),
    )

    assert struggling != mastering

    # the evidence itself differs
    assert "0.25" in struggling and "0.25" not in mastering
    assert "0.9" in mastering and "0.9" not in struggling
    assert "Attempts so far: 3" in struggling
    assert "Attempts so far: 1" in mastering

    # and so do the instructions derived from it
    assert "confront the underlying idea" in struggling
    assert "confront the underlying idea" not in mastering
    assert "history, not current errors" in mastering
    assert "history, not current errors" not in struggling
    assert "re_explain" in struggling
    assert "increase_difficulty" in mastering


# --------------------------------------------------------------------------
# the Visual Explanation Agent implements the plan it is given
# --------------------------------------------------------------------------

def visual_prompt(plan, concept="Binary Search", **kwargs):
    """Capture the prompt the visual agent would send, without sending it."""
    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent["prompt"] = prompt
        # The agent now asks Gemini for a lesson and projects it, so the
        # stubbed model has to return one.
        return fake_lesson()

    original = visual_agent.generate_structured
    visual_agent.generate_structured = _capture
    try:
        visual_agent.create_visual_explanation(
            fake_concept(concept), plan, **kwargs
        )
    finally:
        visual_agent.generate_structured = original
    return sent["prompt"]


def plan_with(style, steps):
    return LearningPlan(
        steps=list(steps), explanation_style=style, estimated_steps=len(steps)
    )


ANALOGY_PLAN = plan_with(
    "analogy-based and example-driven",
    [
        "Introduce a real-world analogy.",
        "Connect the analogy to the concept.",
        "Demonstrate a small concrete example.",
    ],
)


def test_planner_style_and_steps_reach_the_visual_agent():
    """Test 1 — the plan arrives as an instruction, not as raw data."""
    prompt = visual_prompt(ANALOGY_PLAN)

    assert "LEARNING PLAN TO IMPLEMENT" in prompt
    assert "analogy-based and example-driven" in prompt
    for step in ANALOGY_PLAN.steps:
        assert step in prompt, step

    assert "Implement its intent" in prompt
    assert "Do not replace it with a generic walkthrough" in prompt
    assert "CONCEPT INFORMATION" in prompt


def test_plan_steps_arrive_in_the_planners_order():
    """Test 2 — ordering must survive into the prompt."""
    plan = plan_with("step-by-step", [
        "First review sorted arrays.",
        "Second find the midpoint.",
        "Third compare against the target.",
        "Fourth discard the impossible half.",
    ])
    prompt = visual_prompt(plan)

    positions = [prompt.index(step) for step in plan.steps]
    assert positions == sorted(positions), "steps reordered in the prompt"
    for number, step in enumerate(plan.steps, 1):
        assert f"{number}. {step}" in prompt


def test_estimated_steps_is_labelled_as_a_hint_not_a_requirement():
    prompt = visual_prompt(ANALOGY_PLAN)
    assert "Planning hint" in prompt
    assert "estimated 3 steps" in prompt
    # "frames" became "scenes" with the lesson contract; the point of the
    # assertion — that the count is a hint, not a quota — is unchanged.
    assert "more or fewer scenes" in prompt


def test_contrast_plan_reaches_the_agent_with_contrast_guidance():
    """Test 3 — a misconception-shaped plan, with no learner history."""
    plan = plan_with("contrast-driven", [
        "Compare sorted and unsorted arrays.",
        "Show why midpoint elimination depends on ordering.",
        "Demonstrate the correct sorted-array process.",
    ])
    prompt = visual_prompt(plan)

    assert "Compare sorted and unsorted arrays." in prompt
    assert "depends on ordering" in prompt
    assert "show the case that fails alongside the case" in prompt

    # the agent is told the plan's intent, never the learner's past: no
    # history reaches it, and it is told not to invent any
    for history in ("previous attempt", "previously struggled", "mastery",
                    "attempts so far", "not yet disproved", "last graded"):
        assert history not in prompt.lower(), history
    assert "do not invent misconceptions they might hold" in prompt


def test_challenge_plan_reaches_the_agent():
    """Test 4."""
    plan = plan_with("application-focused", [
        "Present a less guided example.",
        "Highlight only the necessary state.",
        "Let the learner reason about the next decision.",
    ])
    prompt = visual_prompt(plan)

    assert "application-focused" in prompt
    assert "Let the learner reason about the next decision." in prompt
    assert "less guided example" in prompt
    assert "leave more of the reasoning to the learner" in prompt


def test_visual_agent_has_no_learner_state_dependency():
    """Test 5 — enforced by inspecting the module's imports."""
    import ast
    import pathlib

    source = pathlib.Path(visual_agent.__file__).read_text(encoding="utf-8")
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)

    forbidden = ("learner_model", "orchestrat", "assessment", "adaptation",
                 "learning_planner")
    for module in imported:
        for banned in forbidden:
            assert banned not in module, (
                f"visual agent must not import {module}"
            )
    assert imported == {"app.models.learning", "app.services.gemini"}, imported


def test_visual_prompt_keeps_the_concept_id_boundary():
    """Test 6."""
    prompt = visual_prompt(ANALOGY_PLAN)
    assert "Binary Search" in prompt
    assert "binary_search" not in prompt
    assert "concept_id" not in prompt
    for field in ("concept", "difficulty", "prerequisites", "subtopics",
                  "learning_objective"):
        assert f'"{field}"' in prompt, field


def test_visual_agent_returns_the_unchanged_public_schema():
    """Test 7 — the contract the frontend depends on is untouched.

    The agent now asks Gemini for a VisualLesson and projects it down,
    so what is checked here is the part that actually matters to a
    caller: the same call still returns the same shape.
    """
    def _stub(prompt, schema, system_instruction=None):
        assert schema is VisualLesson, (
            "the agent generates the richer lesson; frames are derived"
        )
        return fake_lesson(title="Projected lesson")

    original = visual_agent.generate_structured
    visual_agent.generate_structured = _stub
    try:
        result = visual_agent.create_visual_explanation(
            fake_concept("Binary Search"), ANALOGY_PLAN
        )
    finally:
        visual_agent.generate_structured = original

    assert isinstance(result, VisualExplanation)
    assert result.visual_type == "array"
    assert result.title == "Projected lesson"
    assert len(result.steps) == 2, "one frame per scene"
    assert set(VisualExplanation.model_fields) == {
        "visual_type", "title", "description", "steps"
    }
    assert set(VisualStep.model_fields) == {"step", "elements", "explanation"}
    assert set(VisualElement.model_fields) == {"value", "state"}


def test_invalid_visual_output_is_still_rejected():
    """Test 8 — validation must not be weakened."""
    from pydantic import ValidationError

    try:
        VisualElement(value="1", state="mysteriously_gone")
    except ValidationError:
        pass
    else:
        raise AssertionError("an unknown element state must be rejected")

    try:
        VisualExplanation(visual_type="flowchart", title="t",
                          description="d", steps=[])
    except ValidationError:
        pass
    else:
        raise AssertionError("an unsupported visual_type must be rejected")

    try:
        VisualStep(step=1, elements=[VisualElement(value="1", state="default")])
    except ValidationError:
        pass
    else:
        raise AssertionError("a step without an explanation must be rejected")


def test_plain_two_argument_call_still_works():
    """Test 9 — no new mandatory argument."""
    prompt = visual_prompt(fake_plan())
    assert "LEARNING PLAN TO IMPLEMENT" in prompt
    assert "RE-explanation" not in prompt, (
        "a first teaching must not be framed as a re-explanation"
    )


def test_re_explanation_arguments_still_apply_on_top_of_the_plan():
    """The adaptation path keeps working alongside the plan section."""
    prompt = visual_prompt(
        ANALOGY_PLAN,
        explanation_style="counterexample-driven",
        target_misconception="Thinks the array need not be sorted",
        difficulty="beginner",
    )
    assert "LEARNING PLAN TO IMPLEMENT" in prompt
    assert "RE-explanation" in prompt
    assert "Thinks the array need not be sorted" in prompt
    assert "counterexample-driven" in prompt


def test_two_different_plans_produce_different_visual_instructions():
    """Guard against the plan being carried but ignored."""
    analogy = visual_prompt(ANALOGY_PLAN)
    challenge = visual_prompt(plan_with("application-focused", [
        "Present a less guided example.",
        "Let the learner infer the next elimination.",
    ]))

    assert analogy != challenge
    assert "analogy-based and example-driven" in analogy
    assert "analogy-based and example-driven" not in challenge
    assert "Let the learner infer the next elimination." in challenge
    assert "Let the learner infer the next elimination." not in analogy
    assert "estimated 3 steps" in analogy
    assert "estimated 2 steps" in challenge


def test_visual_validity_rules_are_stated():
    """The rules moved from array frames to lesson scenes, and still hold.

    Two assertions here used to check guidance about 'eliminated' and
    'found'. Those states are gone from the generated vocabulary — they
    describe a search rather than a visualization — so what replaces
    them checks the rules that took their place.
    """
    prompt = visual_prompt(ANALOGY_PLAN)
    assert "VISUAL VALIDITY RULES" in prompt
    assert "Order the scenes as the learner should meet them" in prompt
    assert "Write at least two scenes" in prompt
    assert "not just the ones that changed" in prompt
    assert "Every scene needs both" in prompt


# --------------------------------------------------------------------------
# the AssessmentResult drives the adaptation decision
# --------------------------------------------------------------------------

def adaptation_prompt(result, concept_context=None, plan=None, concept="Binary Search"):
    """Capture the prompt the adaptation agent would send, without sending it."""
    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent["prompt"] = prompt
        return fake_decision(action="reassess")

    original = adaptation_agent.generate_structured
    adaptation_agent.generate_structured = _capture
    try:
        adaptation_agent.decide_adaptation(
            fake_concept(concept), plan or fake_plan(), fake_visual(), result,
            concept_context=concept_context,
        )
    finally:
        adaptation_agent.generate_structured = original
    return sent["prompt"]


def decide_with(result, decision, concept_context=None):
    """Run the real decide_adaptation with a stubbed model response."""
    def _stub(prompt, schema, system_instruction=None):
        return decision

    original = adaptation_agent.generate_structured
    adaptation_agent.generate_structured = _stub
    try:
        return adaptation_agent.decide_adaptation(
            fake_concept("Binary Search"), fake_plan(), fake_visual(), result,
            concept_context=concept_context,
        )
    finally:
        adaptation_agent.generate_structured = original


STRUGGLED = fake_result(0.25, "struggling", [SORTEDNESS_LONG])
MASTERED = fake_result(0.92, "mastered")
PARTIAL = fake_result(0.55, "partial")


def test_struggling_result_drives_supportive_adaptation_guidance():
    """Test 1."""
    prompt = adaptation_prompt(STRUGGLED)

    assert "ASSESSMENT RESULT" in prompt
    assert "Score on this answer: 0.25" in prompt
    assert "How this answer was graded: struggling" in prompt
    assert SORTEDNESS_LONG in prompt

    assert "generally re_explain" in prompt
    assert "Do not advance them and do not raise the difficulty" in prompt


def test_mastered_result_supports_progression():
    """Test 2."""
    prompt = adaptation_prompt(MASTERED)

    assert "How this answer was graded: mastered" in prompt
    assert "Misconceptions this answer revealed: none" in prompt
    assert "do not repeat what they have just shown they can do" in prompt
    assert "Move them on or raise the challenge" in prompt


def test_partial_result_is_not_framed_as_mastery():
    """Test 3."""
    prompt = adaptation_prompt(PARTIAL)

    assert "How this answer was graded: partial" in prompt
    assert "Do not restart from zero" in prompt
    assert "they demonstrated some understanding" in prompt
    assert "Score on this answer: 0.55" in prompt


def test_current_result_is_stated_to_outrank_historical_mastery():
    """Test 4 — a weak answer after a strong history."""
    history = concept_history(mastery=0.90, attempts=2,
                              understanding="mastered", active=[])
    prompt = adaptation_prompt(STRUGGLED, concept_context=history)

    assert "LEARNER-MODEL HISTORY" in prompt
    assert "Accumulated mastery estimate before this answer: 0.9" in prompt
    assert "Background only" in prompt
    assert "the assessment result is what happened now and takes precedence" \
        in prompt

    # the current evidence is presented first and as primary
    assert prompt.index("ASSESSMENT RESULT") < prompt.index(
        "LEARNER-MODEL HISTORY"
    )
    assert "It is the primary basis for your decision" in prompt


def test_strong_answer_after_weak_history_also_leads_with_the_answer():
    """Test 4, the mirror case."""
    history = concept_history(mastery=0.20, attempts=3,
                              understanding="struggling",
                              active=[SORTEDNESS_LONG])
    prompt = adaptation_prompt(MASTERED, concept_context=history)

    assert "How this answer was graded: mastered" in prompt
    assert "Accumulated mastery estimate before this answer: 0.2" in prompt
    assert prompt.index("ASSESSMENT RESULT") < prompt.index(
        "LEARNER-MODEL HISTORY"
    )


def test_current_misconceptions_reach_the_adaptation_agent():
    """Test 5."""
    result = fake_result(0.3, "struggling",
                         ["does not understand midpoint elimination"])
    prompt = adaptation_prompt(result)

    assert "Misconceptions this answer actually revealed" in prompt
    assert "does not understand midpoint elimination" in prompt


def test_historical_misconception_is_not_presented_as_current_evidence():
    """Test 6 — the distinction that matters most."""
    history = concept_history(active=[SORTEDNESS_LONG], mastery=0.3)
    result = fake_result(0.9, "mastered")  # this answer revealed nothing
    prompt = adaptation_prompt(result, concept_context=history)

    assert "Misconceptions this answer revealed: none" in prompt
    assert "Misconceptions left open by earlier attempts" in prompt
    assert "These are prior records, NOT evidence from the current answer" \
        in prompt
    assert "do not treat an open record as though the learner has just " \
        "demonstrated it again" in prompt


def test_adaptation_agent_has_no_learner_state_dependency():
    """Tests 7 and 8 — enforced by inspecting the module's imports."""
    import ast
    import pathlib

    source = pathlib.Path(adaptation_agent.__file__).read_text(encoding="utf-8")
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)

    assert imported == {
        "app.models.learner", "app.models.learning", "app.services.gemini"
    }, imported
    for banned in ("learner_model", "orchestrat", "assessment",
                   "learning_planner", "visual_explanation"):
        assert not any(banned in module for module in imported), banned

    # and nothing in the module writes learner state
    for writer in ("update_learner_from_result", "get_or_create_learner",
                   "mastery_score =", "status ="):
        assert writer not in source, writer


def test_contradictory_advance_after_struggling_is_rejected():
    """Test 9."""
    for action in ("move_to_next", "increase_difficulty"):
        try:
            decide_with(STRUGGLED, fake_decision(action=action))
        except ValueError as exc:
            assert action in str(exc)
            assert "struggling" in str(exc)
        else:
            raise AssertionError(f"{action} after struggling must be rejected")


def test_contradictory_reteaching_after_clean_mastery_is_rejected():
    try:
        decide_with(MASTERED, fake_decision(action="re_explain"))
    except ValueError as exc:
        assert "re_explain" in str(exc) and "mastered" in str(exc)
    else:
        raise AssertionError("re_explain after clean mastery must be rejected")


def test_validation_stays_narrow_and_leaves_real_choices_alone():
    """The agent keeps its judgement; only outright contradictions fail."""
    assert decide_with(STRUGGLED, fake_decision(action="re_explain")).action \
        == "re_explain"
    assert decide_with(STRUGGLED, fake_decision(action="reassess")).action \
        == "reassess"
    for action in ("reassess", "re_explain", "increase_difficulty",
                   "move_to_next"):
        assert decide_with(PARTIAL, fake_decision(action=action)).action \
            == action, action
    # mastered but the answer still revealed something: re-teaching is allowed
    flawed_mastery = fake_result(0.85, "mastered", ["a lingering slip"])
    assert decide_with(flawed_mastery,
                       fake_decision(action="re_explain")).action == "re_explain"


def test_learner_model_remains_the_authority_on_state():
    """Test 10 — the decision does not write mastery or misconceptions."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS], score=0.40)
    before = learner_model.get_or_create_learner("L001").model_copy(deep=True)

    # a decision alone changes nothing
    decide_with(fake_result(0.90, "mastered"),
                fake_decision(action="increase_difficulty"))
    assert learner_model.get_or_create_learner("L001") == before

    # the learner model applies the evidence on its own terms
    update_learner_from_result(
        "L001", fake_concept("Binary Search"),
        fake_result(0.90, "mastered"),
        fake_decision(action="increase_difficulty", difficulty="intermediate"),
        explanation_style="visual step-by-step",
        checked_misconceptions=[SORTEDNESS],
    )
    progress = learner_model.get_or_create_learner(
        "L001"
    ).concept_progress["binary_search"]
    assert progress.mastery_score == 0.7  # 0.6*0.9 + 0.4*0.4, unchanged formula
    assert progress.attempts == 2
    assert progress.misconceptions[0].status == "resolved"
    assert len(learner_model.get_or_create_learner("L001").learning_history) == 2


def test_respond_flow_feeds_each_stage_the_right_evidence():
    """Test 11 — result reaches adaptation, prior state reaches it as history."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS], score=0.40)
    install_stubs("Binary Search")
    session = orchestrator.build_learning_session("L001", "Explain binary search")

    captured["stub_result"] = fake_result(0.90, "mastered")
    captured["stub_decision"] = fake_decision(action="increase_difficulty",
                                              difficulty="intermediate")
    outcome = respond("L001", session)

    # the adaptation agent saw the current result...
    assert captured["adapt_result"].score == 0.90
    assert captured["adapt_result"].understanding == "mastered"

    # ...and the learner state as it stood BEFORE this answer
    prior = captured["adapt_concept_context"]
    assert prior is not None
    assert prior.previous_attempts == 1
    assert prior.previous_mastery_score == 0.40, (
        "adaptation must see pre-answer state, not the post-update value"
    )

    # ...and the learner model then applied the same result
    assert outcome.learner.concept_progress["binary_search"].mastery_score == 0.7
    assert outcome.learner.concept_progress["binary_search"].attempts == 2


def test_first_attempt_gives_adaptation_no_history_block():
    """A concept never attempted supplies no prior context to adapt from."""
    reset()
    install_stubs("Binary Search")
    session = orchestrator.build_learning_session("L001", "Explain binary search")
    captured["stub_result"] = fake_result(0.3, "struggling")
    captured["stub_decision"] = fake_decision(action="re_explain")

    respond("L001", session)
    assert captured["adapt_concept_context"] is None


def test_re_explanation_receives_the_adaptation_direction():
    """Test 12 — the decision actually reaches the next explanation."""
    reset()
    install_stubs("Binary Search")
    session = orchestrator.build_learning_session("L001", "Explain binary search")

    captured["stub_result"] = fake_result(0.25, "struggling", [SORTEDNESS_LONG])
    captured["stub_decision"] = fake_decision(
        action="re_explain", style="contrast-driven"
    )
    outcome = respond("L001", session)

    assert outcome.next_visual_explanation is not None
    assert captured["visual_style"] == "contrast-driven", (
        "the decision's style must reach the visual agent"
    )


def test_adaptation_prompt_keeps_the_concept_id_boundary():
    prompt = adaptation_prompt(STRUGGLED,
                               concept_context=concept_history(mastery=0.3))
    assert "Binary Search" in prompt
    assert "binary_search" not in prompt
    assert "concept_id" not in prompt


def test_two_assessment_results_produce_different_adaptation_guidance():
    """The differential test: current evidence must change the instructions."""
    struggling_prompt = adaptation_prompt(STRUGGLED)
    mastered_prompt = adaptation_prompt(MASTERED)

    assert struggling_prompt != mastered_prompt

    # the evidence differs
    assert "0.25" in struggling_prompt and "0.25" not in mastered_prompt
    assert "0.92" in mastered_prompt and "0.92" not in struggling_prompt
    assert "graded: struggling" in struggling_prompt
    assert "graded: mastered" in mastered_prompt
    assert SORTEDNESS_LONG in struggling_prompt
    assert SORTEDNESS_LONG not in mastered_prompt
    assert "Misconceptions this answer revealed: none" in mastered_prompt
    assert "Misconceptions this answer revealed: none" not in struggling_prompt

    # and the two are held to different standards by the validator
    try:
        decide_with(STRUGGLED, fake_decision(action="move_to_next"))
    except ValueError:
        pass
    else:
        raise AssertionError("advancing a struggling learner must be refused")
    assert decide_with(MASTERED,
                       fake_decision(action="move_to_next")).action \
        == "move_to_next"


# --------------------------------------------------------------------------
# the AssessmentResult contract
# --------------------------------------------------------------------------

def graded(score=0.5, understanding="partial", misconceptions=(),
           feedback="You explained the halving step clearly."):
    """Build a result directly, bypassing the grader."""
    return AssessmentResult(
        score=score, understanding=understanding,
        misconceptions=list(misconceptions), feedback=feedback,
    )


def rejects(result, expected_fragment):
    """Assert validation refuses this result, for the stated reason."""
    try:
        validate_assessment_result(result)
    except AssessmentResultInvalid as exc:
        assert expected_fragment in str(exc), (expected_fragment, str(exc))
    else:
        raise AssertionError(f"expected rejection: {expected_fragment}")


def graded_by_agent(judgement, review=None):
    """Run the real evaluate_assessment with a stubbed model response.

    The agent now assembles the result itself — score from the marked
    review, the rest from the model — so this takes the two halves
    separately rather than one ready-made result.
    """
    def _stub(prompt, schema, system_instruction=None):
        return judgement

    original = assessment_agent.generate_structured
    assessment_agent.generate_structured = _stub
    try:
        return assessment_agent.evaluate_assessment(
            fake_concept("Binary Search"), review or plain_review()
        )
    finally:
        assessment_agent.generate_structured = original


def review_scoring(correct, total):
    """A marked review with exactly `correct` of `total` questions right.

    Score is no longer a number a grader picks, so a test that wants a
    particular score has to produce a set of answers that earns it.
    """
    assessment = fake_assessment(
        [fake_question(f"Question {n}?") for n in range(1, total + 1)]
    )
    return grade_submission(
        assessment,
        AssessmentSubmission(
            assessment_id="t",
            answers=[
                SubmittedAnswer(
                    number=number,
                    # "A" is the key on every stub question, so anything
                    # else is wrong.
                    selected_option_id="A" if number <= correct else "B",
                )
                for number in range(1, total + 1)
            ],
        ),
    )


def test_score_at_the_lower_bound_is_valid():
    """Test 1."""
    assert validate_assessment_result(graded(score=0.0)).score == 0.0


def test_score_at_the_upper_bound_is_valid():
    """Test 2."""
    assert validate_assessment_result(graded(score=1.0)).score == 1.0


def test_score_inside_the_range_is_valid():
    """Test 3."""
    for score in (0.01, 0.25, 0.5, 0.734, 0.99):
        assert validate_assessment_result(graded(score=score)).score == score


def test_score_below_zero_is_rejected():
    """Test 4."""
    rejects(graded(score=-0.01), "between 0.0 and 1.0")
    rejects(graded(score=-5.0), "between 0.0 and 1.0")


def test_score_above_one_is_rejected():
    """Test 5."""
    rejects(graded(score=1.01), "between 0.0 and 1.0")
    rejects(graded(score=1.7), "between 0.0 and 1.0")


def test_non_finite_scores_are_rejected():
    """Test 6 — nan slips past a plain range check, so it is caught first."""
    for bad in (float("nan"), float("inf"), float("-inf")):
        rejects(graded(score=bad), "finite number")

    # nan is why the finiteness check exists: comparisons against it are
    # all False, so a range test alone would let it through
    nan = float("nan")
    assert not (0.0 <= nan <= 1.0) and not (nan < 0.0)


def test_invalid_understanding_is_rejected():
    """Test 7 — Pydantic blocks it at construction; validation is the backstop."""
    from pydantic import ValidationError
    try:
        AssessmentResult(score=0.5, understanding="brilliant",
                         misconceptions=[], feedback="ok")
    except ValidationError:
        pass
    else:
        raise AssertionError("Literal must reject an unknown understanding")

    # and if one is smuggled past construction, validation still refuses
    smuggled = AssessmentResult.model_construct(
        score=0.5, understanding="brilliant", misconceptions=[], feedback="ok"
    )
    rejects(smuggled, "understanding must be one of")


def test_empty_feedback_is_rejected():
    """Test 8."""
    rejects(graded(feedback=""), "feedback must not be empty")


def test_whitespace_only_feedback_is_rejected():
    """Test 9."""
    for blank in ("   ", "\n", "\t\t", " \n \t "):
        rejects(graded(feedback=blank), "feedback must not be empty")


def test_valid_misconceptions_are_preserved_exactly():
    """Test 10 — validation reads, it does not rewrite."""
    texts = [SORTEDNESS, "Confuses midpoint with median"]
    result = validate_assessment_result(graded(misconceptions=texts))
    assert result.misconceptions == texts
    assert result.misconceptions is not texts or result.misconceptions == texts


def test_blank_and_non_string_misconceptions_are_rejected():
    rejects(graded(misconceptions=["  "]), "misconceptions[0] is blank")
    rejects(graded(misconceptions=[SORTEDNESS, ""]), "misconceptions[1] is blank")

    smuggled = AssessmentResult.model_construct(
        score=0.5, understanding="partial", misconceptions=[42],
        feedback="ok",
    )
    rejects(smuggled, "must be a string")


def test_validation_does_not_impose_a_score_to_understanding_mapping():
    """The explicitly-required test: no invented educational thresholds."""
    surprising = [
        (0.9, "struggling"),
        (0.2, "mastered"),
        (0.0, "mastered"),
        (1.0, "struggling"),
        (0.5, "mastered"),
        (0.5, "struggling"),
    ]
    for score, understanding in surprising:
        result = validate_assessment_result(
            graded(score=score, understanding=understanding)
        )
        assert result.score == score
        assert result.understanding == understanding

    # nor is understanding derived from score anywhere in the model layer
    import pathlib
    source = pathlib.Path(
        learner_model.__file__
    ).read_text(encoding="utf-8")
    for threshold in ("0.8", "0.4"):
        assert f"score >= {threshold}" not in source
        assert f"score > {threshold}" not in source


def test_current_answer_misconceptions_stay_separate_from_history():
    """Test 11 — the contract says 'this answer', and nothing merges history."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS], score=0.3)
    history = learner_model.build_concept_context("L001", "binary_search")
    assert history.active_misconceptions == [SORTEDNESS]

    # a later answer that reveals nothing is graded as revealing nothing
    clean = validate_assessment_result(graded(score=0.9, understanding="mastered"))
    assert clean.misconceptions == [], (
        "a historical record must not appear as current evidence"
    )

    # and the recorded history is untouched by grading
    after = learner_model.build_concept_context("L001", "binary_search")
    assert after.active_misconceptions == [SORTEDNESS]


def test_valid_result_passes_through_the_agent_unchanged():
    """Test 12 — the grader's judgement is carried, not rewritten."""
    judgement = AssessmentJudgement(
        understanding="partial", misconceptions=[SORTEDNESS],
        feedback="Close.",
    )
    returned = graded_by_agent(judgement, review=review_scoring(3, 4))

    assert returned.understanding == "partial"
    assert returned.misconceptions == [SORTEDNESS]
    assert returned.feedback == "Close."
    # and the score is the marking, not anything the model said
    assert returned.score == 0.75


def test_the_grader_cannot_set_the_score():
    """Score is arithmetic over the marking, so the model has no say in it."""
    judgement = AssessmentJudgement(
        understanding="mastered", misconceptions=[], feedback="Excellent.",
    )
    for correct, total, expected in [(0, 5, 0.0), (4, 5, 0.8), (5, 5, 1.0)]:
        returned = graded_by_agent(
            judgement, review=review_scoring(correct, total)
        )
        assert returned.score == expected, (correct, total, returned.score)
        # understanding is still the grader's, however the marking went
        assert returned.understanding == "mastered"


def test_an_invalid_grade_never_reaches_adaptation():
    """Test 13 — the boundary stops the flow before anything acts on it."""
    reset()
    install_stubs("Binary Search")
    session = orchestrator.build_learning_session("L001", "Explain binary search")

    reached = {"adaptation": False, "update": False}

    def _bad_evaluate(concept, review):
        # the real validator, on a grade that breaks the contract
        return assessment_agent.validate_assessment_result(
            graded(score=1.4, understanding="mastered")
        )

    def _watch_adapt(concept, plan, visual, result, concept_context=None):
        reached["adaptation"] = True
        return fake_decision()

    orchestrator.evaluate_assessment = _bad_evaluate
    orchestrator.decide_adaptation = _watch_adapt

    before = learner_model.get_or_create_learner("L001").model_copy(deep=True)
    try:
        respond("L001", session)
    except AssessmentResultInvalid:
        pass
    else:
        raise AssertionError("an invalid grade must abort the flow")

    assert reached["adaptation"] is False, "adaptation must not have run"
    assert learner_model.get_or_create_learner("L001") == before, (
        "no learner state may be written from an invalid grade"
    )


def test_targeted_misconception_behaviour_is_untouched():
    """Test 14 — the resolution lifecycle still works through validation."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS], score=0.3)

    # graded clean on a question that targeted it -> resolved
    answer_attempt(demonstrated=[], checked=SORTEDNESS, score=0.9,
                   understanding="mastered")
    progress = learner_model.get_or_create_learner(
        "L001"
    ).concept_progress["binary_search"]
    assert progress.misconceptions[0].status == "resolved"

    # demonstrated again -> reopened
    answer_attempt(demonstrated=[SORTEDNESS], score=0.2)
    assert progress.misconceptions[0].status == "active"
    assert len(progress.misconceptions) == 1


def test_mastery_update_behaviour_is_untouched():
    """Test 15 — the 0.6/0.4 formula is unaffected by the new boundary."""
    reset()
    answer_attempt(score=0.40)
    answer_attempt(score=0.90)
    progress = learner_model.get_or_create_learner(
        "L001"
    ).concept_progress["binary_search"]
    assert progress.mastery_score == 0.7
    assert progress.attempts == 2


def test_respond_flow_still_works_with_a_valid_grade():
    """Test 16."""
    reset()
    install_stubs("Binary Search")
    session = orchestrator.build_learning_session("L001", "Explain binary search")

    captured["stub_result"] = graded(score=0.85, understanding="mastered",
                                     feedback="Well reasoned.")
    captured["stub_decision"] = fake_decision(action="increase_difficulty",
                                              difficulty="intermediate")
    outcome = respond("L001", session)

    assert outcome.result.score == 0.85
    assert outcome.decision.action == "increase_difficulty"
    assert outcome.learner.concept_progress["binary_search"].mastery_score == 0.85
    assert len(outcome.learner.learning_history) == 1


def test_grading_prompt_states_the_contract():
    """§3 — the reading rules the validator deliberately does not enforce."""
    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent["system_instruction"] = system_instruction
        return AssessmentJudgement(
            understanding="partial", misconceptions=[], feedback="ok"
        )

    original = assessment_agent.generate_structured
    assessment_agent.generate_structured = _capture
    try:
        assessment_agent.evaluate_assessment(
            fake_concept("Binary Search"), plain_review()
        )
    finally:
        assessment_agent.generate_structured = original

    instruction = sent["system_instruction"]
    # which questions went wrong, not just how many
    assert "WHICH questions went wrong matters more than how many" in instruction
    # misconceptions must come from the evidence, not from a stereotype
    assert "not on what a learner at this level" in instruction
    # understanding is judged, not derived from the proportion
    assert "rather than from the proportion alone" in instruction
    assert "Never blank" in instruction
    # the marking is not the grader's to revisit
    assert "not yours to revisit" in instruction


# --------------------------------------------------------------------------
# the adaptation decision is executed faithfully
# --------------------------------------------------------------------------

def respond_with(decision, result=None, learner_id="L001",
                 answer="an answer", concept="Binary Search"):
    """Run the real respond flow with a stubbed grade and decision."""
    install_stubs(concept)
    session = orchestrator.build_learning_session(learner_id, "Explain it")
    captured["stub_result"] = result or fake_result(0.25, "struggling",
                                                    [SORTEDNESS_LONG])
    captured["stub_decision"] = decision
    captured["visual_calls"] = 0
    outcome = respond(learner_id, session)
    return session, outcome


def test_re_explain_generates_a_new_visual_explanation():
    """Test 1."""
    reset()
    _, outcome = respond_with(fake_decision(action="re_explain",
                                            style="contrast-driven"))
    assert outcome.next_visual_explanation is not None
    assert captured["visual_calls"] == 1, "exactly one new explanation"
    assert captured["visual_action"] == "re_explain"


def test_re_explain_passes_the_target_misconception_through():
    """Test 2."""
    reset()
    decision = AdaptationDecision(
        action="re_explain", reason="r",
        target_misconception=SORTEDNESS_LONG,
        new_explanation_style="contrast-driven", difficulty="beginner",
    )
    respond_with(decision)
    assert captured["visual_target"] == SORTEDNESS_LONG


def test_re_explain_passes_the_new_explanation_style_through():
    """Test 3."""
    reset()
    respond_with(fake_decision(action="re_explain", style="analogy-driven"))
    assert captured["visual_style"] == "analogy-driven"


def test_re_explain_passes_the_requested_difficulty_through():
    """Test 4."""
    reset()
    respond_with(fake_decision(action="re_explain", style="x",
                               difficulty="beginner"))
    assert captured["visual_difficulty"] == "beginner"


def test_re_explain_keeps_the_same_concept():
    """Test 5 — adaptation re-teaches; it never switches subject."""
    reset()
    session, _ = respond_with(fake_decision(action="re_explain", style="x"))
    assert captured["visual_concept"].concept_id == session.concept.concept_id
    assert captured["visual_concept"].concept == "Binary Search"


def test_re_explain_does_not_reuse_the_previous_explanation():
    """Test 6 — stale output must not be passed off as adaptation."""
    reset()
    session, outcome = respond_with(fake_decision(action="re_explain",
                                                  style="contrast-driven"))
    previous = session.visual_explanation
    fresh = outcome.next_visual_explanation

    assert fresh is not previous, "the previous object was handed back"
    assert fresh.title != previous.title, "the visual agent was not re-run"
    assert fresh.title == "generated for re_explain"


def test_increase_difficulty_is_not_framed_as_a_struggling_re_explanation():
    """Test 7."""
    reset()
    _, outcome = respond_with(
        fake_decision(action="increase_difficulty", difficulty="intermediate"),
        result=fake_result(0.95, "mastered"),
    )
    assert outcome.next_visual_explanation is not None
    assert captured["visual_action"] == "increase_difficulty"
    assert captured["visual_difficulty"] == "intermediate"
    assert captured["visual_target"] is None, (
        "a mastered learner has no misconception to target"
    )

    # and the prompt the real agent would build says so
    prompt = visual_prompt(
        fake_plan(), difficulty="intermediate",
        adaptation_action="increase_difficulty",
    )
    assert "raise the challenge" in prompt
    assert "did not grasp it" not in prompt
    assert "do not repeat the basics" in prompt


def test_move_to_next_generates_no_explanation():
    """Test 8 — no next-concept mechanism exists, so nothing is invented."""
    reset()
    _, outcome = respond_with(
        fake_decision(action="move_to_next"),
        result=fake_result(0.95, "mastered"),
    )
    assert outcome.next_visual_explanation is None
    assert captured["visual_calls"] == 0
    assert outcome.decision.action == "move_to_next", "the decision survives"


def test_reassess_updates_mastery_exactly_once_and_teaches_nothing():
    """Test 9."""
    reset()
    answer_attempt(score=0.40)
    _, outcome = respond_with(
        fake_decision(action="reassess"),
        result=fake_result(0.90, "partial"),
    )

    progress = outcome.learner.concept_progress["binary_search"]
    assert progress.attempts == 2, "one answer, one attempt"
    assert progress.mastery_score == 0.7, "0.6*0.9 + 0.4*0.4, applied once"
    assert len(outcome.learner.learning_history) == 2
    assert outcome.next_visual_explanation is None
    assert captured["visual_calls"] == 0


def test_the_decision_alone_mutates_no_learner_state():
    """Test 10."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS], score=0.40)
    before = learner_model.get_or_create_learner("L001").model_copy(deep=True)

    decide_with(fake_result(0.9, "mastered"),
                fake_decision(action="increase_difficulty"))

    assert learner_model.get_or_create_learner("L001") == before


def test_learner_model_records_the_selected_action():
    """Test 11."""
    reset()
    for action, result in (
        ("re_explain", fake_result(0.2, "struggling")),
        ("reassess", fake_result(0.5, "partial")),
        ("move_to_next", fake_result(0.95, "mastered")),
    ):
        reset()
        _, outcome = respond_with(fake_decision(action=action, style="x"),
                                  result=result)
        assert outcome.learner.learning_history[-1].adaptation_action == action


def test_misconception_resolution_survives_the_execution_change():
    """Test 12."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS], score=0.3)
    answer_attempt(demonstrated=[], checked=SORTEDNESS, score=0.9,
                   understanding="mastered")
    progress = learner_model.get_or_create_learner(
        "L001"
    ).concept_progress["binary_search"]
    assert progress.misconceptions[0].status == "resolved"

    answer_attempt(demonstrated=[SORTEDNESS], score=0.2)
    assert progress.misconceptions[0].status == "active"
    assert len(progress.misconceptions) == 1


def test_mastery_formula_survives_the_execution_change():
    """Test 13."""
    reset()
    answer_attempt(score=0.40)
    answer_attempt(score=0.90)
    progress = learner_model.get_or_create_learner(
        "L001"
    ).concept_progress["binary_search"]
    assert progress.mastery_score == 0.7
    assert progress.attempts == 2


def test_respond_flow_remains_intact_end_to_end():
    """Test 14."""
    reset()
    _, outcome = respond_with(
        fake_decision(action="re_explain", style="contrast-driven"),
        result=fake_result(0.25, "struggling", [SORTEDNESS_LONG]),
    )
    assert outcome.result.score == 0.25
    assert outcome.decision.action == "re_explain"
    assert outcome.next_visual_explanation is not None
    progress = outcome.learner.concept_progress["binary_search"]
    assert progress.attempts == 1
    assert progress.mastery_score == 0.25
    assert [m.misconception for m in progress.misconceptions] == [
        SORTEDNESS_LONG
    ]


def test_re_explain_works_without_a_target_misconception():
    """Test 15."""
    reset()
    decision = AdaptationDecision(
        action="re_explain", reason="r", target_misconception=None,
        new_explanation_style="analogy-driven", difficulty="beginner",
    )
    _, outcome = respond_with(decision)
    assert outcome.next_visual_explanation is not None
    assert captured["visual_target"] is None
    assert captured["visual_style"] == "analogy-driven"

    prompt = visual_prompt(fake_plan(), explanation_style="analogy-driven",
                           adaptation_action="re_explain")
    assert "RE-explanation" in prompt
    assert "analogy-driven" in prompt
    assert "confront it head on" not in prompt


def test_re_explain_works_without_a_new_explanation_style():
    """Test 16 — the plan's own style remains the fallback."""
    reset()
    decision = AdaptationDecision(
        action="re_explain", reason="r",
        target_misconception=SORTEDNESS_LONG,
        new_explanation_style=None, difficulty="beginner",
    )
    _, outcome = respond_with(decision)
    assert outcome.next_visual_explanation is not None
    assert captured["visual_style"] is None
    assert captured["visual_target"] == SORTEDNESS_LONG
    # A plan still reaches the agent and its style still applies — it is
    # now the re-plan's style rather than the original's, because
    # re_explain asks the Planner again.
    assert captured["visual_plan"] is captured["plans_built"][-1]
    assert captured["visual_plan"].explanation_style

    prompt = visual_prompt(fake_plan(), target_misconception=SORTEDNESS_LONG,
                           adaptation_action="re_explain")
    assert "Use this explanation style instead" not in prompt
    assert "diagram-driven" in prompt, "the plan's own style survives"


def test_visual_agent_is_told_the_decision_is_not_its_to_second_guess():
    """§2 — the agent implements; it does not re-judge the learner."""
    prompt = visual_prompt(fake_plan(), explanation_style="contrast-driven",
                           adaptation_action="re_explain")
    assert "These instructions come from the Adaptation Agent" in prompt
    assert "Carry them out" in prompt
    assert "not yours to judge whether the learner is struggling" in prompt


def test_the_two_teaching_actions_are_framed_differently():
    """The same arguments must not produce the same instruction."""
    re_explain = visual_prompt(fake_plan(), difficulty="beginner",
                               adaptation_action="re_explain")
    harder = visual_prompt(fake_plan(), difficulty="advanced",
                           adaptation_action="increase_difficulty")

    assert re_explain != harder
    assert "did not grasp it" in re_explain
    assert "did not grasp it" not in harder
    assert "already shown they understand" in harder
    assert "already shown they understand" not in re_explain


# --------------------------------------------------------------------------
# increase_difficulty re-plans before re-teaching
# --------------------------------------------------------------------------

def harder(difficulty="intermediate"):
    return fake_decision(action="increase_difficulty", difficulty=difficulty)


STRONG = fake_result(0.95, "mastered")


def test_increase_difficulty_asks_the_planner_for_a_new_plan():
    """Test 1."""
    reset()
    respond_with(harder(), result=STRONG)
    # one plan for the original lesson, one for the harder re-teach
    assert captured["plan_calls"] == 2
    assert captured["plan_raise_to"] == "intermediate"


def test_re_explain_re_plans_against_the_attempt_that_caused_it():
    """Test 2 — re-explaining now asks the Planner what to do differently.

    This test used to assert the opposite: that re_explain reused the
    original plan and only passed a style and a misconception to the
    Visual Explanation Agent. That left the agent implementing steps
    written before the learner got anything wrong. The Planner owns how
    a concept is taught, so it is the Planner that is asked — with the
    learner's record as it stands after the attempt.
    """
    reset()
    respond_with(fake_decision(action="re_explain", style="contrast-driven"))

    assert captured["plan_calls"] == 2, "re_explain must ask for a new plan"
    assert captured["plan_raise_to"] is None, "it is not a harder lesson"
    assert captured["plan_context"] is not None, "learner-wide evidence reaches it"
    assert captured["plan_concept_context"] is not None, (
        "the concept's own history reaches it"
    )
    # and the new plan, not the old one, is what gets taught
    assert captured["visual_plan"] is captured["plans_built"][-1]
    assert captured["visual_style"] == "contrast-driven"
    assert captured["visual_action"] == "re_explain"


def test_move_to_next_neither_plans_nor_teaches():
    """Test 3."""
    reset()
    _, outcome = respond_with(fake_decision(action="move_to_next"),
                              result=STRONG)
    assert captured["plan_calls"] == 1
    assert captured["visual_calls"] == 0
    assert outcome.next_visual_explanation is None


def test_reassess_neither_plans_nor_teaches():
    """Test 4."""
    reset()
    _, outcome = respond_with(fake_decision(action="reassess"),
                              result=fake_result(0.5, "partial"))
    assert captured["plan_calls"] == 1
    assert captured["visual_calls"] == 0
    assert outcome.next_visual_explanation is None


def test_replan_receives_the_same_concept():
    """Test 5 and 11."""
    reset()
    session, _ = respond_with(harder(), result=STRONG)
    assert captured["plan_concept"].concept_id == session.concept.concept_id
    assert captured["plan_concept"].concept == "Binary Search"
    assert captured["visual_concept"].concept_id == session.concept.concept_id


def test_replan_receives_the_learner_wide_context():
    """Test 6."""
    reset()
    answer_attempt(concept="Heap", demonstrated=[], score=0.9,
                   understanding="mastered")
    respond_with(harder(), result=STRONG)

    learner_ctx = captured["plan_context"]
    assert learner_ctx is not None
    assert learner_ctx.has_prior_experience() is True
    assert "Heap" in learner_ctx.concepts_studied


def test_replan_receives_the_concept_specific_history():
    """Test 7 — including the attempt that triggered the decision."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS], score=0.40)
    respond_with(harder(), result=STRONG)

    concept_ctx = captured["plan_concept_context"]
    assert concept_ctx is not None
    assert concept_ctx.concept_id == "binary_search"
    assert concept_ctx.previous_attempts == 2, (
        "the answer just given must be part of the evidence re-planned from"
    )
    assert concept_ctx.previous_mastery_score == 0.73  # 0.6*0.95 + 0.4*0.4
    assert concept_ctx.previous_understanding == "mastered"


def test_replan_is_not_given_stale_pre_answer_evidence():
    """The reason the update moved ahead of the re-plan.

    Planning from pre-answer state would hand the Planner a record
    saying the learner is struggling alongside an instruction to make
    the lesson harder.
    """
    reset()
    answer_attempt(demonstrated=[SORTEDNESS], score=0.20)
    before = learner_model.build_concept_context("L001", "binary_search")
    assert before.previous_mastery_score == 0.20
    assert before.active_misconceptions == [SORTEDNESS]

    respond_with(
        harder(),
        result=fake_result(0.95, "mastered"),
        answer="a strong answer",
    )

    concept_ctx = captured["plan_concept_context"]
    assert concept_ctx.previous_mastery_score != 0.20, "stale mastery"
    assert concept_ctx.previous_mastery_score == 0.65  # 0.6*0.95 + 0.4*0.2
    assert concept_ctx.previous_attempts == 2


def test_requested_difficulty_reaches_the_planner():
    """Test 8."""
    reset()
    for level in ("intermediate", "advanced"):
        reset()
        respond_with(harder(level), result=STRONG)
        assert captured["plan_raise_to"] == level


def test_the_new_plan_is_what_reaches_the_visual_agent():
    """Tests 9, 10 and 12."""
    reset()
    session, outcome = respond_with(harder(), result=STRONG)

    original = session.plan
    replanned = captured["plans_built"][-1]
    delivered = captured["visual_plan"]

    assert delivered is replanned, "the visual agent got the new plan"
    assert delivered is not original, "the original plan was reused"
    assert delivered.explanation_style == "replanned-2"
    assert original.explanation_style == "diagram-driven"
    assert outcome.next_visual_explanation is not None
    assert captured["visual_action"] == "increase_difficulty"
    assert captured["visual_difficulty"] == "intermediate"


def test_planning_step_mutates_no_learner_state():
    """Test 13 — the re-plan reads; only the update writes, and only once."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS], score=0.40)

    recorded = {}

    def _watch_plan(concept, learner_context=None, concept_context=None,
                    raise_difficulty_to=None):
        # snapshot the learner exactly as the planner sees them
        recorded["during"] = learner_model.get_or_create_learner(
            "L001"
        ).model_copy(deep=True)
        return fake_plan(style="replanned")

    install_stubs("Binary Search")
    session = orchestrator.build_learning_session("L001", "Explain it")
    orchestrator.create_learning_plan = _watch_plan
    captured["stub_result"] = STRONG
    captured["stub_decision"] = harder()

    outcome = respond("L001", session)

    after = learner_model.get_or_create_learner("L001")
    assert recorded["during"] == after, (
        "planning must not change learner state"
    )
    progress = outcome.learner.concept_progress["binary_search"]
    assert progress.attempts == 2, "exactly one update for one answer"
    assert len(outcome.learner.learning_history) == 2


def test_recorded_action_is_still_increase_difficulty():
    """Test 14."""
    reset()
    _, outcome = respond_with(harder(), result=STRONG)
    assert outcome.learner.learning_history[-1].adaptation_action == \
        "increase_difficulty"
    assert outcome.decision.action == "increase_difficulty"


def test_mastery_formula_unchanged_by_replanning():
    """Test 15."""
    reset()
    answer_attempt(score=0.40)
    _, outcome = respond_with(harder(), result=fake_result(0.90, "mastered"))
    progress = outcome.learner.concept_progress["binary_search"]
    assert progress.mastery_score == 0.7
    assert progress.attempts == 2


def test_misconception_lifecycle_unchanged_by_replanning():
    """Test 16."""
    reset()
    answer_attempt(demonstrated=[SORTEDNESS], score=0.3)
    install_stubs("Binary Search")
    captured["stub_assessment"] = fake_assessment([
        fake_question("Why sorted?", target=SORTEDNESS),
        fake_question("What is the midpoint for?", type="reasoning"),
    ])
    session = orchestrator.build_learning_session("L001", "Explain it")
    captured["stub_result"] = fake_result(0.9, "mastered")
    captured["stub_decision"] = harder()

    outcome = respond("L001", session)
    records = outcome.learner.concept_progress["binary_search"].misconceptions
    assert len(records) == 1
    assert records[0].status == "resolved"
    assert records[0].last_checked_attempt == 2


def test_re_explain_adaptation_fields_still_pass_through():
    """Test 17."""
    reset()
    decision = AdaptationDecision(
        action="re_explain", reason="r",
        target_misconception=SORTEDNESS_LONG,
        new_explanation_style="analogy-driven", difficulty="beginner",
    )
    _, outcome = respond_with(decision)
    assert captured["visual_target"] == SORTEDNESS_LONG
    assert captured["visual_style"] == "analogy-driven"
    assert captured["visual_difficulty"] == "beginner"
    assert outcome.next_visual_explanation is not None


def test_respond_flow_intact_for_the_harder_branch():
    """Test 18."""
    reset()
    _, outcome = respond_with(harder(), result=STRONG)
    assert outcome.result.score == 0.95
    assert outcome.decision.action == "increase_difficulty"
    assert outcome.next_visual_explanation is not None
    assert outcome.learner.concept_progress["binary_search"].attempts == 1
    assert outcome.learner.current_level == "intermediate"


def test_planner_prompt_states_the_raise_difficulty_direction():
    """§4 — the direction is labelled and distinguished from normal planning."""
    plain = planner_prompt(concept_context=concept_history(mastery=0.7))
    raised = planner_prompt(concept_context=concept_history(mastery=0.7),
                            raise_difficulty_to="advanced")

    assert "ADAPTATION DIRECTION" not in plain
    assert raised != plain

    assert "ADAPTATION DIRECTION — raise the difficulty" in raised
    assert "SAME concept at this level: advanced" in raised
    assert "already shown they can do this at the earlier level" in raised
    assert "Do not fall back to remedial teaching" in raised
    assert "Do not restate the previous plan in harder words" in raised
    assert "evidence above still applies" in raised

    # the learner's evidence is still there alongside the direction
    assert "CONCEPT-SPECIFIC HISTORICAL CONTEXT" in raised
    assert "0.7" in raised


def test_raise_difficulty_direction_is_absent_without_the_decision():
    """Normal planning must be untouched."""
    assert "ADAPTATION DIRECTION" not in planner_prompt()
    assert "ADAPTATION DIRECTION" not in planner_prompt(
        learner_context=experienced_learner_context()
    )


if __name__ == "__main__":
    # Close the route to the live API before a single test runs.
    from no_database import install as close_database
    from no_gemini import install as close_gemini

    close_gemini()
    close_database()

    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failures = 0
    for test in tests:
        try:
            test()
        except AssertionError as exc:
            failures += 1
            print(f"[FAIL] {test.__name__}\n       {exc}")
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"[ERROR] {test.__name__}\n        {type(exc).__name__}: {exc}")
        else:
            print(f"[PASS] {test.__name__}")
    print(f"\n{len(tests) - failures}/{len(tests)} passed")
    sys.exit(1 if failures else 0)
