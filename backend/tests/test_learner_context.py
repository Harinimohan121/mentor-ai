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

from app.agents import assessment as assessment_agent
from app.agents.learning_planner import create_learning_plan
from app.models.learner import ConceptLearningContext, LearnerContext
from app.models.learning import (
    AdaptationDecision,
    Assessment,
    AssessmentQuestion,
    AssessmentResult,
    ConceptAnalysis,
    LearningPlan,
    VisualElement,
    VisualExplanation,
    VisualStep,
)
from app.orchestration import orchestrator
from app.services import learner_model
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


def fake_visual():
    return VisualExplanation(
        visual_type="array",
        title="Stub visual",
        description="Stub.",
        steps=[
            VisualStep(
                step=1,
                elements=[VisualElement(value="1", state="default")],
                explanation="Stub step.",
            )
        ],
    )


def fake_question():
    return AssessmentQuestion(
        question="Why?", type="conceptual", difficulty="beginner"
    )


def fake_result(score=0.3, understanding="struggling", misconceptions=()):
    return AssessmentResult(
        score=score,
        understanding=understanding,
        misconceptions=list(misconceptions),
        feedback="stub feedback",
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

    def _analyze(prompt):
        captured["prompt"] = prompt
        return fake_concept(concept_name)

    def _plan(concept, learner_context=None, concept_context=None):
        captured["plan_concept"] = concept
        captured["plan_context"] = learner_context
        captured["plan_concept_context"] = concept_context
        return fake_plan()

    def _visual(concept, plan, explanation_style=None,
                target_misconception=None, difficulty=None):
        captured["visual_style"] = explanation_style
        return fake_visual()

    def _assessment(concept, plan, visual, concept_context=None):
        captured["assessment_concept"] = concept
        captured["assessment_concept_context"] = concept_context
        return Assessment(questions=[fake_question()])

    def _evaluate(concept, question, answer):
        return captured.get("stub_result", fake_result())

    def _adapt(concept, plan, visual, result):
        return captured.get("stub_decision", fake_decision())

    orchestrator.analyze_concept = _analyze
    orchestrator.create_learning_plan = _plan
    orchestrator.create_visual_explanation = _visual
    orchestrator.create_assessment = _assessment
    orchestrator.evaluate_answer = _evaluate
    orchestrator.decide_adaptation = _adapt


def seed_binary_search(learner_id="L001"):
    """Give a learner real Binary Search history via the normal update path."""
    update_learner_from_result(
        learner_id,
        "Binary Search",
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
        "Binary Search"
    ].model_copy(deep=True)

    orchestrator.build_learning_session("L001", "Explain heaps")

    learner = learner_model.get_or_create_learner("L001")

    # Binary Search untouched
    after = learner.concept_progress["Binary Search"]
    assert after == before, "Binary Search progress must not change"
    assert after.mastery_score == 0.3
    assert after.attempts == 1

    # Heap gained no progress merely by being requested
    assert "Heap" not in learner.concept_progress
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
        "Binary Search"
    ]
    assert progress.mastery_score == 0.3, "mastery must survive a re-request"
    assert progress.attempts == 1, "requesting a lesson is not an attempt"
    assert progress.misconceptions == ["Does not understand sortedness"]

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
    assert l001.concept_progress["Binary Search"].mastery_score == 0.3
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

    outcome = orchestrator.process_learner_answer(
        "L001",
        session.concept,
        session.plan,
        session.visual_explanation,
        session.assessment.questions[0],
        "a weak answer",
    )

    assert outcome.result.score == 0.3
    assert outcome.decision.action == "re_explain"
    assert outcome.next_visual_explanation is not None, "re_explain must re-teach"
    assert captured["visual_style"] == "counterexample-driven"

    progress = outcome.learner.concept_progress["Binary Search"]
    assert progress.attempts == 1
    assert progress.mastery_score == 0.3
    assert progress.misconceptions == ["Does not understand sortedness"]
    assert len(outcome.learner.learning_history) == 1


def test_mastered_branch_still_skips_re_explanation():
    reset()
    install_stubs("Binary Search")
    session = orchestrator.build_learning_session("L001", "Explain binary search")

    captured["stub_result"] = fake_result(1.0, "mastered")
    captured["stub_decision"] = fake_decision(
        action="increase_difficulty", difficulty="intermediate"
    )

    outcome = orchestrator.process_learner_answer(
        "L001", session.concept, session.plan, session.visual_explanation,
        session.assessment.questions[0], "a strong answer",
    )

    assert outcome.decision.action == "increase_difficulty"
    assert outcome.next_visual_explanation is None
    assert outcome.learner.current_level == "intermediate"


# --------------------------------------------------------------------------
# context building details
# --------------------------------------------------------------------------

def test_context_separates_styles_that_worked_from_styles_that_did_not():
    reset()
    update_learner_from_result(
        "L001", "Binary Search", fake_result(0.2, "struggling"),
        fake_decision(), explanation_style="dense prose",
    )
    update_learner_from_result(
        "L001", "Heap", fake_result(1.0, "mastered"),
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
        "Heap",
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
    assert ctx.previous_misconceptions == ["Does not understand sortedness"]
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
    assert after.concept_progress["Binary Search"].attempts == 1
    assert after.concept_progress["Binary Search"].mastery_score == 0.3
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
    outcome = orchestrator.process_learner_answer(
        "L001", session.concept, session.plan, session.visual_explanation,
        session.assessment.questions[0], "a much better answer",
    )

    keys = list(outcome.learner.concept_progress)
    assert keys == ["Binary Search"], f"expected one entry, got {keys}"

    progress = outcome.learner.concept_progress["Binary Search"]
    assert progress.attempts == 2
    assert progress.mastery_score == 0.8
    assert len(outcome.learner.learning_history) == 2


def test_other_concepts_untouched_after_resumption():
    """Test 6 — Heap stays at exactly 0.9 while Binary Search moves."""
    reset()
    seed_binary_search("L001")
    seed_heap("L001")
    install_stubs("Binary Search")

    heap_before = learner_model.get_or_create_learner("L001").concept_progress[
        "Heap"
    ].model_copy(deep=True)

    session = orchestrator.build_learning_session("L001", "Explain binary search")
    captured["stub_result"] = fake_result(0.8, "mastered")
    captured["stub_decision"] = fake_decision(action="increase_difficulty")
    outcome = orchestrator.process_learner_answer(
        "L001", session.concept, session.plan, session.visual_explanation,
        session.assessment.questions[0], "better answer",
    )

    assert outcome.learner.concept_progress["Binary Search"].mastery_score == 0.8
    assert outcome.learner.concept_progress["Heap"] == heap_before
    assert outcome.learner.concept_progress["Heap"].mastery_score == 0.9


def test_previous_evidence_is_framed_as_historical():
    """Test 7 — the model's own shape says 'previous', not 'current'."""
    reset()
    seed_binary_search("L001")

    ctx = learner_model.build_concept_context("L001", "Binary Search")
    fields = set(ConceptLearningContext.model_fields)

    evidence_fields = fields - {"concept"}
    assert evidence_fields, "context should carry evidence"
    for name in evidence_fields:
        assert name.startswith("previous_"), (
            f"{name} should be named as historical evidence, not current state"
        )

    for name in ("mastery_score", "misconceptions", "attempts", "understanding"):
        assert name not in fields, (
            f"{name} without a 'previous_' prefix reads as current truth"
        )

    assert "may since have been resolved" in (
        ConceptLearningContext.model_fields["previous_misconceptions"].description
    )
    assert ctx.previous_mastery_score == 0.3


def test_planner_refuses_another_concepts_evidence():
    """The guard: one concept's evidence must never teach another."""
    reset()
    seed_binary_search("L001")
    binary_ctx = learner_model.build_concept_context("L001", "Binary Search")

    try:
        create_learning_plan(fake_concept("Heap"), concept_context=binary_ctx)
    except ValueError as exc:
        assert "Binary Search" in str(exc) and "Heap" in str(exc)
    else:
        raise AssertionError("planner must reject a mismatched concept context")


def test_concept_lookup_tolerates_casing_from_the_agent():
    """Concept names are model output; casing should not fork a duplicate."""
    reset()
    seed_binary_search("L001")

    ctx = learner_model.build_concept_context("L001", "binary  search")
    assert ctx is not None, "a casing difference must still match"
    assert ctx.concept == "Binary Search"

    update_learner_from_result(
        "L001", "binary search", fake_result(0.7, "partial"),
        fake_decision(), explanation_style="visual step-by-step",
    )
    learner = learner_model.get_or_create_learner("L001")
    assert list(learner.concept_progress) == ["Binary Search"], (
        f"casing must not fork a record: {list(learner.concept_progress)}"
    )
    assert learner.concept_progress["Binary Search"].attempts == 2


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
    assert ctx.previous_misconceptions == ["Does not understand sortedness"]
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
    ctx = learner_model.build_concept_context("L001", "Binary Search")

    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent["prompt"] = prompt
        sent["system_instruction"] = system_instruction
        return Assessment(questions=[fake_question()])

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
    binary_ctx = learner_model.build_concept_context("L001", "Binary Search")

    try:
        assessment_agent.create_assessment(
            fake_concept("Heap"), fake_plan(), fake_visual(),
            concept_context=binary_ctx,
        )
    except ValueError as exc:
        assert "Binary Search" in str(exc) and "Heap" in str(exc)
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
    assert after.concept_progress["Binary Search"].attempts == 1
    assert after.concept_progress["Binary Search"].mastery_score == 0.3
    assert after.concept_progress["Binary Search"].misconceptions == [
        "Does not understand sortedness"
    ]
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
    outcome = orchestrator.process_learner_answer(
        "L001", session.concept, session.plan, session.visual_explanation,
        session.assessment.questions[0], "a much better answer",
    )

    progress = outcome.learner.concept_progress["Binary Search"]
    assert progress.attempts == 2
    assert progress.mastery_score == 0.8
    assert len(outcome.learner.learning_history) == 2
    assert list(outcome.learner.concept_progress) == ["Binary Search"]


if __name__ == "__main__":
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
