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
    ConceptLearningContext,
    ConceptProgress,
    LearnerContext,
    LearnerProfile,
    LearningHistory,
    Level,
    MisconceptionRecord,
    _match_key,
)
from app.models.learning import (
    AdaptationDecision,
    AssessmentResult,
    ConceptAnalysis,
)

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


def build_concept_context(
    learner_id: str, concept_id: str
) -> ConceptLearningContext | None:
    """Gather what this learner already did on ONE concept.

    Looked up by canonical concept_id, so a differently-spelled name for
    the same concept still finds the same history — and no name-matching
    is needed here at all.

    Returns None when they have never attempted it, which is what keeps a
    brand-new concept free of any prior-concept evidence: there is simply
    nothing to pass on.

    Reads a single ConceptProgress and only the history entries carrying
    that same concept_id, so no other concept's evidence can be picked
    up along the way.
    """
    learner = get_or_create_learner(learner_id)
    progress = learner.concept_progress.get(concept_id)
    if progress is None:
        return None

    entries = [
        entry
        for entry in learner.learning_history
        if entry.concept_id == concept_id
    ]

    actions: list[str] = []
    for entry in entries:
        _add_unique(actions, entry.adaptation_action)

    return ConceptLearningContext(
        concept_id=progress.concept_id,
        concept=progress.concept,
        previous_mastery_score=progress.mastery_score,
        previous_attempts=progress.attempts,
        active_misconceptions=[
            record.misconception
            for record in progress.misconceptions
            if record.status == "active"
        ],
        resolved_misconceptions=[
            record.misconception
            for record in progress.misconceptions
            if record.status == "resolved"
        ],
        previous_explanation_strategies=list(progress.explanation_strategies_used),
        previous_understanding=entries[-1].understanding if entries else None,
        previous_adaptation_actions=actions,
    )


def build_learner_context(learner_id: str) -> LearnerContext:
    """Project a learner's profile down to what may inform a NEW concept.

    Concept-specific evidence — mastery scores, misconceptions, attempt
    counts — is dropped here rather than filtered later when a prompt is
    written, because LearnerContext cannot represent it at all. A learner
    who struggled with Binary Search therefore starts Heaps with no
    inherited mastery, which is the whole point.

    Creates the profile if this learner is new. Creating a profile is not
    evidence of learning: the returned context simply has no history, and
    concept_progress stays empty until an answer is actually graded.
    """
    learner = get_or_create_learner(learner_id)

    styles_used: list[str] = []
    led_to_mastery: list[str] = []
    led_to_struggling: list[str] = []

    # Styles recorded against concepts, including ones proposed by an
    # adaptation decision and then actually generated.
    for progress in learner.concept_progress.values():
        for style in progress.explanation_strategies_used:
            _add_unique(styles_used, style)

    # History additionally says how each style actually went.
    for entry in learner.learning_history:
        _add_unique(styles_used, entry.explanation_style)
        if entry.understanding == "mastered":
            _add_unique(led_to_mastery, entry.explanation_style)
        elif entry.understanding == "struggling":
            _add_unique(led_to_struggling, entry.explanation_style)

    return LearnerContext(
        current_level=learner.current_level,
        # Display names, not ids: this goes into a prompt for a model to
        # read, and 'Binary Search' reads better than 'binary_search'.
        concepts_studied=sorted(
            progress.concept for progress in learner.concept_progress.values()
        ),
        explanation_styles_used=styles_used,
        styles_that_led_to_mastery=led_to_mastery,
        styles_that_led_to_struggling=led_to_struggling,
    )


def _add_unique(items: list[str], value: str | None) -> None:
    """Append value unless it is empty or already present."""
    if value and value not in items:
        items.append(value)


def _record_misconception_evidence(
    progress: ConceptProgress,
    demonstrated: list[str],
    checked: list[str],
    attempt: int,
) -> None:
    """Fold one attempt's evidence into this concept's misconception records.

    Two independent signals, deliberately not conflated:

      demonstrated  what this attempt actually revealed
      checked       which past misconceptions its questions set out to test

    `checked` is a list because one assessment asks several questions and
    more than one of them may target a past misconception. Each is
    settled on its own evidence; they are not pooled.

    A misconception is only ever marked resolved when it was explicitly
    checked AND the attempt showed no sign of it. Absence alone proves
    nothing — a learner not asked about something reveals nothing about
    it, so unchecked records keep the status they had.
    """
    by_key = {
        _match_key(record.misconception): record
        for record in progress.misconceptions
    }

    demonstrated_keys: set[str] = set()
    for text in demonstrated:
        key = _match_key(text)
        if not key:
            continue
        demonstrated_keys.add(key)

        record = by_key.get(key)
        if record is None:
            record = MisconceptionRecord(
                misconception=text,
                status="active",
                first_observed_attempt=attempt,
            )
            progress.misconceptions.append(record)
            by_key[key] = record
        else:
            # Seen again — reopens it if a previous check had resolved it.
            record.status = "active"

    for target in checked:
        key = _match_key(target)
        if not key:
            continue
        record = by_key.get(key)
        if record is None:
            # An unmatched target changes nothing: better to leave a
            # record active than to resolve one on a name we cannot
            # confidently tie to it.
            continue
        record.last_checked_attempt = attempt
        record.status = "active" if key in demonstrated_keys else "resolved"


# Weight given to the newest assessment when updating mastery.
#
# 0.6 leans toward recent evidence without discarding history: a single
# strong answer after a weak one lifts mastery substantially but not all
# the way, and one bad answer after several good ones dents the estimate
# rather than erasing them. A much higher value collapses back to
# last-score-wins, which is what this replaces; a much lower one makes a
# learner who has genuinely improved look stuck for several attempts.
# Chosen deliberately as one visible constant, not tuned against data.
MASTERY_ALPHA = 0.6

# Stored mastery is rounded so state stays readable and comparisons are
# exact; 0.6*0.9 + 0.4*0.4 should read as 0.7, not 0.7000000000000001.
_MASTERY_PRECISION = 4


def _blend_mastery(previous: float, score: float) -> float:
    """Fold a new score into the running mastery estimate.

    Exponentially weighted: recent evidence counts for more, older
    evidence still counts. Both inputs are already clamped, so the
    result is a weighted average of two values in 0..1 and stays in
    range; it is clamped again anyway to keep that guarantee local.
    """
    blended = MASTERY_ALPHA * score + (1 - MASTERY_ALPHA) * previous
    return round(_clamp_score(blended), _MASTERY_PRECISION)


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
    concept: ConceptAnalysis,
    assessment_result: AssessmentResult,
    adaptation_decision: AdaptationDecision,
    explanation_style: str | None = None,
    checked_misconceptions: list[str] | None = None,
) -> LearnerProfile:
    """Record one evaluated attempt against a learner's profile.

    Called once per completed assessment, not once per question. A
    five-question sitting is five pieces of evidence about one attempt:
    attempts goes up by one, mastery moves once, and one history entry is
    written. Updating per question would let the length of the question
    set drive the mastery estimate.

    `explanation_style` is the style the learner just worked through. The
    decision's new_explanation_style is recorded too when present, since
    that explanation actually gets generated — both count as tried.

    `checked_misconceptions` are the misconception targets of the
    questions the learner actually answered. They are what allows a past
    misconception to be marked resolved: without them, evidence of
    absence is not evidence of resolution.

    Takes the whole ConceptAnalysis rather than an id and a name, so the
    identity used as the storage key and the name stored for display
    always come from the same object and cannot be mismatched.

    One completed assessment yields three distinct things, kept distinct:

      assessment_result.score          what this one attempt scored
      assessment_result.understanding  how the grader read this attempt
      progress.mastery_score           the accumulated estimate, updated
                                       here and nowhere else

    Mastery is driven by the score alone. Misconception state is updated
    from the same interaction but is separate qualitative evidence:
    resolving a misconception does not itself raise mastery, and holding
    one does not by itself lower it.
    """
    learner = get_or_create_learner(learner_id)

    # Keyed by canonical identity, so a differently-spelled name for the
    # same concept updates this record instead of forking a new one.
    progress = learner.concept_progress.get(concept.concept_id)
    if progress is None:
        progress = ConceptProgress(
            concept_id=concept.concept_id, concept=concept.concept
        )
        learner.concept_progress[concept.concept_id] = progress

    score = _clamp_score(assessment_result.score)

    # First evidence for a concept sets the estimate outright — there is
    # no prior belief to blend with, and seeding an arbitrary starting
    # mastery would invent evidence the learner never produced.
    is_first_attempt = progress.attempts == 0

    progress.attempts += 1
    progress.mastery_score = (
        score if is_first_attempt else _blend_mastery(progress.mastery_score, score)
    )

    _record_misconception_evidence(
        progress,
        demonstrated=assessment_result.misconceptions,
        checked=checked_misconceptions or [],
        attempt=progress.attempts,
    )

    _add_unique(progress.explanation_strategies_used, explanation_style)
    _add_unique(
        progress.explanation_strategies_used,
        adaptation_decision.new_explanation_style,
    )

    learner.learning_history.append(
        LearningHistory(
            concept_id=concept.concept_id,
            concept=concept.concept,
            score=score,
            mastery_after_attempt=progress.mastery_score,
            understanding=assessment_result.understanding,
            adaptation_action=adaptation_decision.action,
            explanation_style=explanation_style,
        )
    )

    learner.current_level = _step_level(
        learner.current_level, adaptation_decision.difficulty
    )

    return learner
