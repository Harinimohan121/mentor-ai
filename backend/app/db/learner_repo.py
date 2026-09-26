"""Turning a LearnerProfile into rows, and rows back into a LearnerProfile.

This is the whole of the learner model's persistence, and deliberately
the whole of it: no mastery arithmetic, no misconception lifecycle, no
level stepping. Those are rules about learning and they stay in
services/learner_model.py, where they can be tested without a database
and where a reader looking for "how does mastery work" finds them.

What happens here is translation. The learner model works on one
LearnerProfile aggregate; `load` builds that aggregate from rows and
`save` writes it back. Saving the whole aggregate rather than diffing it
is a choice: a learner has a handful of concepts and a few dozen history
entries, the update happens once per assessment, and a diff would add a
second place for the state's shape to be known — and to drift.
"""

from __future__ import annotations

import uuid

from app.db.models import (
    ConceptProgressRow,
    ExplanationStrategyRow,
    Learner,
    LearningHistoryRow,
    MisconceptionRow,
)
from app.db.session import current_session
from app.models.learner import (
    ConceptProgress,
    LearnerProfile,
    LearningHistory,
    MisconceptionRecord,
    _match_key,
)


class InvalidLearnerId(ValueError):
    """A learner id that is not a Supabase user UUID reached persistence."""


def as_user_id(learner_id: str) -> uuid.UUID:
    """The authenticated user's UUID, or a loud failure.

    Every learner id is now a Supabase Auth user id. Parsing it here
    means a caller that somehow still holds an old-style handle like
    'L001' fails at the boundary instead of creating a row keyed by
    something nobody can authenticate as.
    """
    try:
        return uuid.UUID(str(learner_id))
    except (ValueError, AttributeError, TypeError) as exc:
        raise InvalidLearnerId(
            "learner identity must be an authenticated user id"
        ) from exc


def load(learner_id: str) -> LearnerProfile | None:
    """Read this learner's whole profile, or None if they have none yet."""
    session = current_session()
    user_id = as_user_id(learner_id)

    learner = session.get(Learner, user_id)
    if learner is None:
        return None

    progress: dict[str, ConceptProgress] = {}
    for row in learner.concept_progress:
        progress[row.concept_id] = ConceptProgress(
            concept_id=row.concept_id,
            concept=row.concept,
            mastery_score=row.mastery_score,
            attempts=row.attempts,
            misconceptions=[
                MisconceptionRecord(
                    misconception=record.description,
                    status=record.status,
                    first_observed_attempt=record.first_observed_attempt,
                    last_checked_attempt=record.last_checked_attempt,
                )
                for record in row.misconceptions
            ],
            explanation_strategies_used=[
                strategy.strategy for strategy in row.strategies
            ],
        )

    return LearnerProfile(
        learner_id=str(user_id),
        current_level=learner.current_level,
        concept_progress=progress,
        learning_history=[
            LearningHistory(
                concept_id=entry.concept_id,
                concept=entry.concept,
                score=entry.score,
                mastery_after_attempt=entry.mastery_after_attempt,
                understanding=entry.understanding,
                adaptation_action=entry.adaptation_action,
                explanation_style=entry.explanation_style,
            )
            for entry in learner.history
        ],
    )


def save(profile: LearnerProfile) -> None:
    """Write the profile back, inside whatever transaction is open.

    Never commits. The caller decides what belongs in one unit of work,
    and for an assessment that is this update together with the record
    saying the assessment was answered — so that no restart can leave a
    learner whose mastery moved but whose submission was never recorded.
    """
    session = current_session()
    user_id = as_user_id(profile.learner_id)

    learner = session.get(Learner, user_id)
    if learner is None:
        learner = Learner(user_id=user_id, current_level=profile.current_level)
        session.add(learner)
        session.flush()
    else:
        learner.current_level = profile.current_level

    _save_progress(session, learner, profile)
    _append_history(session, learner, profile)
    session.flush()


def _save_progress(session, learner: Learner, profile: LearnerProfile) -> None:
    """Bring each concept's row, misconceptions and strategies up to date."""
    existing = {row.concept_id: row for row in learner.concept_progress}

    for concept_id, progress in profile.concept_progress.items():
        row = existing.get(concept_id)
        if row is None:
            row = ConceptProgressRow(
                user_id=learner.user_id,
                concept_id=concept_id,
                concept=progress.concept,
            )
            learner.concept_progress.append(row)
            session.flush()
        row.concept = progress.concept
        row.mastery_score = progress.mastery_score
        row.attempts = progress.attempts

        _save_misconceptions(session, row, progress)
        _save_strategies(session, row, progress)


def _save_misconceptions(session, row: ConceptProgressRow, progress) -> None:
    """Update or insert one record per distinct misunderstanding.

    Matched on the same normalized key the in-memory model deduplicates
    with, so a misconception whose wording drifts between attempts
    updates its record rather than forking a second one. Records are
    never deleted: 'resolved' is a status, and a misconception that
    stopped being demonstrated is part of the learner's history.
    """
    by_key = {record.match_key: record for record in row.misconceptions}

    for record in progress.misconceptions:
        key = _match_key(record.misconception)
        stored = by_key.get(key)
        if stored is None:
            stored = MisconceptionRow(
                user_id=row.user_id,
                concept_id=row.concept_id,
                description=record.misconception,
                match_key=key,
                status=record.status,
                first_observed_attempt=record.first_observed_attempt,
                last_checked_attempt=record.last_checked_attempt,
            )
            row.misconceptions.append(stored)
            by_key[key] = stored
        else:
            stored.status = record.status
            stored.last_checked_attempt = record.last_checked_attempt
            stored.first_observed_attempt = record.first_observed_attempt


def _save_strategies(session, row: ConceptProgressRow, progress) -> None:
    """Append styles not already recorded for this concept."""
    known = {strategy.strategy for strategy in row.strategies}
    for style in progress.explanation_strategies_used:
        if style in known:
            continue
        row.strategies.append(
            ExplanationStrategyRow(
                user_id=row.user_id,
                concept_id=row.concept_id,
                strategy=style,
            )
        )
        known.add(style)


def _append_history(session, learner: Learner, profile: LearnerProfile) -> None:
    """Write whichever history entries are new.

    History is append-only and the profile carries the full list, so the
    new entries are whatever comes after the count already stored. This
    relies on the learner model never rewriting or reordering past
    attempts — which it does not, and cannot without changing what
    `mastery_after_attempt` means.
    """
    already = len(learner.history)

    for entry in profile.learning_history[already:]:
        learner.history.append(
            LearningHistoryRow(
                user_id=learner.user_id,
                concept_id=entry.concept_id,
                concept=entry.concept,
                score=entry.score,
                mastery_after_attempt=entry.mastery_after_attempt,
                understanding=entry.understanding,
                adaptation_action=entry.adaptation_action,
                explanation_style=entry.explanation_style,
            )
        )
