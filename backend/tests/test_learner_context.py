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
from app.agents import learning_planner as planner_agent
from app.agents import visual_explanation as visual_agent
from app.agents.learning_planner import create_learning_plan
from app.models.identity import concept_id_for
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

    progress = outcome.learner.concept_progress["binary_search"]
    assert progress.attempts == 1
    assert progress.mastery_score == 0.3
    assert [m.misconception for m in progress.misconceptions] == [
        "Does not understand sortedness"
    ]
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
    outcome = orchestrator.process_learner_answer(
        "L001", session.concept, session.plan, session.visual_explanation,
        session.assessment.questions[0], "a much better answer",
    )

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
    outcome = orchestrator.process_learner_answer(
        "L001", session.concept, session.plan, session.visual_explanation,
        session.assessment.questions[0], "better answer",
    )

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
    outcome = orchestrator.process_learner_answer(
        "L001", session.concept, session.plan, session.visual_explanation,
        session.assessment.questions[0], "a better answer",
    )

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
    outcome = orchestrator.process_learner_answer(
        "L001", session.concept, session.plan, session.visual_explanation,
        session.assessment.questions[0], "a much better answer",
    )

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
    """One evaluated answer, straight through the real update path."""
    return update_learner_from_result(
        learner_id, fake_concept(concept),
        fake_result(score, understanding, demonstrated),
        fake_decision(), explanation_style="visual step-by-step",
        checked_misconception=checked,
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

    session = orchestrator.build_learning_session("L001", "Explain binary search")

    probing_question = AssessmentQuestion(
        question="Why must the array be sorted before searching?",
        type="conceptual",
        difficulty="beginner",
        misconception_target=SORTEDNESS,
    )
    captured["stub_result"] = fake_result(0.9, "mastered")
    captured["stub_decision"] = fake_decision(action="increase_difficulty")

    outcome = orchestrator.process_learner_answer(
        "L001", session.concept, session.plan, session.visual_explanation,
        probing_question, "Because otherwise you cannot discard a half.",
    )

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

    outcome = orchestrator.process_learner_answer(
        "L001", session.concept, session.plan, session.visual_explanation,
        session.assessment.questions[0], "a good answer",
    )

    records = outcome.learner.concept_progress["binary_search"].misconceptions
    assert records[0].status == "active", (
        "an untargeted question must not resolve anything"
    )


def test_grading_prompt_hides_the_misconception_target():
    """The grader must not be told what to look for."""
    reset()
    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent["prompt"] = prompt
        return fake_result(0.9, "mastered")

    original = assessment_agent.generate_structured
    assessment_agent.generate_structured = _capture
    try:
        assessment_agent.evaluate_answer(
            fake_concept("Binary Search"),
            AssessmentQuestion(
                question="Why must the array be sorted?",
                type="conceptual",
                difficulty="beginner",
                misconception_target=SORTEDNESS,
            ),
            "Because otherwise you cannot discard half.",
        )
    finally:
        assessment_agent.generate_structured = original

    assert "Why must the array be sorted?" in sent["prompt"]
    assert SORTEDNESS not in sent["prompt"], (
        "priming the grader would destroy the resolution signal"
    )
    assert "misconception_target" not in sent["prompt"]


def test_assessment_prompt_lists_only_active_misconceptions():
    reset()
    answer_attempt(demonstrated=[SORTEDNESS, "Confuses midpoint with median"])
    answer_attempt(demonstrated=["Confuses midpoint with median"],
                   checked=SORTEDNESS, score=0.6, understanding="partial")
    ctx = learner_model.build_concept_context("L001", "binary_search")

    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent["prompt"] = prompt
        return Assessment(questions=[fake_question()])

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
        return Assessment(questions=[fake_question()])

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
        (visual_agent, fake_visual(),
         lambda: visual_agent.create_visual_explanation(concept, fake_plan())),
        (assessment_agent, Assessment(questions=[fake_question()]),
         lambda: assessment_agent.create_assessment(
             concept, fake_plan(), fake_visual())),
        (assessment_agent, fake_result(),
         lambda: assessment_agent.evaluate_answer(
             concept, fake_question(), "an answer")),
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

    assert len(sent["prompts"]) == 5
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
    session = orchestrator.build_learning_session("L001", "Explain binary search")

    captured["stub_result"] = fake_result(0.90, "mastered")
    captured["stub_decision"] = fake_decision(
        action="increase_difficulty", difficulty="intermediate"
    )
    probing = AssessmentQuestion(
        question="Why must the array be sorted?",
        type="conceptual", difficulty="beginner",
        misconception_target=SORTEDNESS,
    )
    outcome = orchestrator.process_learner_answer(
        "L001", session.concept, session.plan, session.visual_explanation,
        probing, "Because otherwise a half cannot be ruled out.",
    )

    progress = outcome.learner.concept_progress["binary_search"]
    assert progress.attempts == 2
    assert progress.mastery_score == 0.70
    assert outcome.result.score == 0.90, "the raw score is not overwritten"

    assert len(outcome.learner.learning_history) == 2
    assert outcome.learner.learning_history[-1].mastery_after_attempt == 0.70
    assert progress.misconceptions[0].status == "resolved"
    assert outcome.decision.action == "increase_difficulty"
    assert outcome.next_visual_explanation is None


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
        return fake_visual()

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
    assert "more or fewer visual frames" in prompt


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
    """Test 7 — the contract the frontend depends on is untouched."""
    expected = fake_visual()

    def _stub(prompt, schema, system_instruction=None):
        assert schema is VisualExplanation
        return expected

    original = visual_agent.generate_structured
    visual_agent.generate_structured = _stub
    try:
        result = visual_agent.create_visual_explanation(
            fake_concept("Binary Search"), ANALOGY_PLAN
        )
    finally:
        visual_agent.generate_structured = original

    assert isinstance(result, VisualExplanation)
    assert result is expected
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
    prompt = visual_prompt(ANALOGY_PLAN)
    assert "VISUAL VALIDITY RULES" in prompt
    assert "Number the steps from 1 upward" in prompt
    assert "still a valid candidate" in prompt
    assert "only for an element the example actually locates" in prompt
    assert "non-empty explanation" in prompt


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
