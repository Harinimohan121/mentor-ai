"""Behavioural tests for the learner model.

These exercise state logic, not the model API, so they construct
AssessmentResult/AdaptationDecision directly and spend no Gemini quota.

Run:  .venv/Scripts/python.exe tests/test_learner_model.py
Written as plain asserts in test_* functions, so `pytest` picks them up
unchanged if the project adopts it later.
"""

import os
import sys
from typing import get_args

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.models.learner import AdaptationAction
from app.models.learning import (
    AdaptationDecision,
    AssessmentResult,
    ConceptAnalysis,
)
from app.services import learner_model
from app.services.learner_model import reset, update_learner_from_result


def concept_analysis(name):
    """A minimal real ConceptAnalysis, so concept_id is derived properly."""
    return ConceptAnalysis(
        concept=name,
        difficulty="beginner",
        prerequisites=[],
        subtopics=[],
        learning_objective=f"Understand {name}.",
    )


def result(score, understanding, misconceptions=()):
    return AssessmentResult(
        score=score,
        understanding=understanding,
        misconceptions=list(misconceptions),
        feedback="test feedback",
    )


def decision(action="re_explain", style=None, difficulty="beginner", target=None):
    return AdaptationDecision(
        action=action,
        reason="test reason",
        target_misconception=target,
        new_explanation_style=style,
        difficulty=difficulty,
    )


def test_action_values_stay_in_step_with_adaptation_decision():
    """learner.py duplicates AdaptationDecision's action values; catch drift."""
    mirrored = set(get_args(AdaptationAction))
    source = set(get_args(AdaptationDecision.model_fields["action"].annotation))
    assert mirrored == source, f"drifted: {mirrored ^ source}"


def test_first_struggling_attempt():
    reset()
    learner = update_learner_from_result(
        "L001",
        concept_analysis("Binary Search"),
        result(0.3, "struggling", ["Does not understand sortedness"]),
        decision(action="re_explain", style="counterexample-driven"),
        explanation_style="visual step-by-step",
    )

    progress = learner.concept_progress["binary_search"]
    assert progress.attempts == 1
    assert progress.mastery_score == 0.3
    assert [m.misconception for m in progress.misconceptions] == [
        "Does not understand sortedness"
    ]
    assert progress.misconceptions[0].status == "active"
    assert progress.misconceptions[0].first_observed_attempt == 1
    assert progress.misconceptions[0].last_checked_attempt is None
    assert progress.explanation_strategies_used == [
        "visual step-by-step",
        "counterexample-driven",
    ]

    assert len(learner.learning_history) == 1
    entry = learner.learning_history[0]
    assert entry.concept == "Binary Search"
    assert entry.score == 0.3
    assert entry.understanding == "struggling"
    assert entry.adaptation_action == "re_explain"
    assert entry.explanation_style == "visual step-by-step"


def test_second_attempt_updates_mastery_and_appends_history():
    reset()
    update_learner_from_result(
        "L001", concept_analysis("Binary Search"),
        result(0.3, "struggling", ["Does not understand sortedness"]),
        decision(), explanation_style="visual step-by-step",
    )
    learner = update_learner_from_result(
        "L001", concept_analysis("Binary Search"),
        result(0.8, "mastered"),
        decision(action="increase_difficulty", difficulty="intermediate"),
        explanation_style="counterexample-driven",
    )

    progress = learner.concept_progress["binary_search"]
    assert progress.attempts == 2
    # mastery blends rather than replacing: 0.6*0.8 + 0.4*0.3
    assert progress.mastery_score == 0.6
    assert len(learner.learning_history) == 2
    assert [h.score for h in learner.learning_history] == [0.3, 0.8]
    assert [h.mastery_after_attempt for h in learner.learning_history] == [0.3, 0.6]


def test_same_misconception_is_not_duplicated():
    reset()
    same = "Does not understand sortedness"
    update_learner_from_result(
        "L001", concept_analysis("Binary Search"), result(0.3, "struggling", [same]),
        decision(), explanation_style="visual step-by-step",
    )
    learner = update_learner_from_result(
        "L001", concept_analysis("Binary Search"), result(0.4, "partial", [same]),
        decision(), explanation_style="visual step-by-step",
    )

    progress = learner.concept_progress["binary_search"]
    assert [m.misconception for m in progress.misconceptions] == [same], (
        progress.misconceptions
    )
    assert progress.attempts == 2
    # the repeated style must not be duplicated either
    assert progress.explanation_strategies_used == ["visual step-by-step"]


def test_second_concept_leaves_the_first_intact():
    reset()
    update_learner_from_result(
        "L001", concept_analysis("Binary Search"),
        result(0.3, "struggling", ["Does not understand sortedness"]),
        decision(), explanation_style="visual step-by-step",
    )
    learner = update_learner_from_result(
        "L001", concept_analysis("Linked List"), result(0.9, "mastered"),
        decision(action="move_to_next"), explanation_style="diagram-driven",
    )

    assert set(learner.concept_progress) == {"binary_search", "linked_list"}

    binary = learner.concept_progress["binary_search"]
    assert binary.attempts == 1
    assert binary.mastery_score == 0.3
    assert [m.misconception for m in binary.misconceptions] == [
        "Does not understand sortedness"
    ]

    linked = learner.concept_progress["linked_list"]
    assert linked.attempts == 1
    assert linked.mastery_score == 0.9
    assert len(learner.learning_history) == 2


def test_learners_are_isolated_from_each_other():
    reset()
    update_learner_from_result(
        "L001", concept_analysis("Binary Search"),
        result(0.3, "struggling", ["Does not understand sortedness"]),
        decision(), explanation_style="visual step-by-step",
    )
    l002 = update_learner_from_result(
        "L002", concept_analysis("Binary Search"), result(1.0, "mastered"),
        decision(action="increase_difficulty", difficulty="intermediate"),
        explanation_style="visual step-by-step",
    )
    l001 = learner_model.get_or_create_learner("L001")

    assert l001.concept_progress["binary_search"].mastery_score == 0.3
    assert l002.concept_progress["binary_search"].mastery_score == 1.0
    assert [
        m.misconception
        for m in l001.concept_progress["binary_search"].misconceptions
    ] == ["Does not understand sortedness"]
    assert l002.concept_progress["binary_search"].misconceptions == []
    assert len(l001.learning_history) == 1
    assert len(l002.learning_history) == 1
    assert l001.current_level == "beginner"
    assert l002.current_level == "intermediate"


def test_new_learner_starts_blank():
    reset()
    learner = learner_model.get_or_create_learner("L999")
    assert learner.learner_id == "L999"
    assert learner.current_level == "beginner"
    assert learner.concept_progress == {}
    assert learner.learning_history == []


def test_level_moves_one_step_at_a_time():
    """One strong answer must not promote a beginner straight to advanced."""
    reset()
    learner = update_learner_from_result(
        "L003", concept_analysis("Binary Search"), result(1.0, "mastered"),
        decision(action="increase_difficulty", difficulty="advanced"),
        explanation_style="visual step-by-step",
    )
    assert learner.current_level == "intermediate", learner.current_level

    learner = update_learner_from_result(
        "L003", concept_analysis("Binary Search"), result(1.0, "mastered"),
        decision(action="increase_difficulty", difficulty="advanced"),
        explanation_style="visual step-by-step",
    )
    assert learner.current_level == "advanced"


def test_out_of_range_score_is_clamped_not_crashed():
    """AssessmentResult.score is unvalidated; mastery_score requires 0-1."""
    reset()
    learner = update_learner_from_result(
        "L004", concept_analysis("Binary Search"), result(1.7, "mastered"),
        decision(action="move_to_next"), explanation_style="visual step-by-step",
    )
    assert learner.concept_progress["binary_search"].mastery_score == 1.0

    learner = update_learner_from_result(
        "L004", concept_analysis("Binary Search"), result(-0.5, "struggling"),
        decision(), explanation_style="visual step-by-step",
    )
    # -0.5 clamps to 0.0, then blends: 0.6*0.0 + 0.4*1.0
    mastery = learner.concept_progress["binary_search"].mastery_score
    assert mastery == 0.4
    assert 0.0 <= mastery <= 1.0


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
        except Exception as exc:  # noqa: BLE001 - surface any error per-test
            failures += 1
            print(f"[ERROR] {test.__name__}\n        {type(exc).__name__}: {exc}")
        else:
            print(f"[PASS] {test.__name__}")
    print(f"\n{len(tests) - failures}/{len(tests)} passed")
    sys.exit(1 if failures else 0)
