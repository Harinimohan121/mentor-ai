"""Mentor's memory of its learners.

In-memory only for now — restarting the server forgets everyone. State
lives in Pydantic models rather than loose dicts precisely so the same
shapes can back a database table later without rewriting this logic.

Responsibility boundary: the Assessment Agent reports what the learner
understood, the Adaptation Agent decides what to do next, and this
service decides what is worth remembering. Neither agent knows learners
exist.
"""

from app.models.learner import (
    ConceptProgress,
    LearnerProfile,
    LearningHistory,
    Level,
)
from app.models.learning import AdaptationDecision, AssessmentResult

_learners: dict[str, LearnerProfile] = {}

_LEVELS: tuple[Level, ...] = ("beginner", "intermediate", "advanced")


def get_or_create_learner(learner_id: str) -> LearnerProfile:
    """Return this learner's profile, starting a blank one if new."""
    if learner_id not in _learners:
        _learners[learner_id] = LearnerProfile(learner_id=learner_id)
    return _learners[learner_id]


def reset() -> None:
    """Forget every learner. Used by tests to isolate cases."""
    _learners.clear()


def _add_unique(items: list[str], value: str | None) -> None:
    """Append value unless it is empty or already present."""
    if value and value not in items:
        items.append(value)


def _clamp_score(score: float) -> float:
    """Keep a model-produced score inside the 0.0-1.0 the models require.

    AssessmentResult.score is deliberately an unconstrained float so that
    Gemini's structured output stays simple, but mastery_score is
    validated 0-1. Clamping here bridges the two without weakening either.
    """
    return max(0.0, min(1.0, score))


def _step_level(current: Level, target: Level) -> Level:
    """Move at most one level toward target.

    A single strong answer should not promote a beginner straight to
    advanced, so movement is capped at one step per evaluated attempt in
    whichever direction the adaptation decision points.
    """
    current_index = _LEVELS.index(current)
    target_index = _LEVELS.index(target)
    if target_index > current_index:
        return _LEVELS[current_index + 1]
    if target_index < current_index:
        return _LEVELS[current_index - 1]
    return current


def update_learner_from_result(
    learner_id: str,
    concept: str,
    assessment_result: AssessmentResult,
    adaptation_decision: AdaptationDecision,
    explanation_style: str | None = None,
) -> LearnerProfile:
    """Record one evaluated attempt against a learner's profile.

    `explanation_style` is the style the learner just worked through. The
    decision's new_explanation_style is recorded too when present, since
    that explanation actually gets generated — both count as tried.
    """
    learner = get_or_create_learner(learner_id)

    progress = learner.concept_progress.get(concept)
    if progress is None:
        progress = ConceptProgress(concept=concept)
        learner.concept_progress[concept] = progress

    score = _clamp_score(assessment_result.score)

    progress.attempts += 1
    progress.mastery_score = score

    for misconception in assessment_result.misconceptions:
        _add_unique(progress.misconceptions, misconception)

    _add_unique(progress.explanation_strategies_used, explanation_style)
    _add_unique(
        progress.explanation_strategies_used,
        adaptation_decision.new_explanation_style,
    )

    learner.learning_history.append(
        LearningHistory(
            concept=concept,
            score=score,
            understanding=assessment_result.understanding,
            adaptation_action=adaptation_decision.action,
            explanation_style=explanation_style,
        )
    )

    learner.current_level = _step_level(
        learner.current_level, adaptation_decision.difficulty
    )

    return learner
