"""The answer key, and the record that a sitting has already been answered.

Two jobs, both of which used to be a Python dictionary.

The first is why the store existed at all: the correct option ids must
not reach the browser, so the full assessment stays server-side and the
learner is handed an opaque handle. A dictionary did that perfectly well
right up until the process restarted, at which point a learner mid-
assessment was told to start again.

The second is why it had to become a table. An assessment is one
sitting, and the handle is that sitting's identity, so submitting it
twice must mark it once. In memory that held for as long as the process
did. Here the primary key on `assessment_submissions.assessment_id` is
the claim, made inside the same transaction as the learner update — so
two concurrent submissions cannot both win, and a restart between the
two does not reopen the question.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db.models import AssessmentRow, AssessmentSubmissionRow
from app.db.session import current_session
from app.models.learning import Assessment


class SubmissionAlreadyRecorded(RuntimeError):
    """This sitting was claimed by another transaction. Replay instead."""


class UnknownAssessment(ValueError):
    """No assessment matches this handle for this learner and concept."""


def _user_id(learner_id: str) -> uuid.UUID:
    from app.db.learner_repo import as_user_id

    return as_user_id(learner_id)


def store(
    assessment_id: str,
    learner_id: str,
    concept_id: str,
    assessment: Assessment,
) -> None:
    """Keep an issued assessment, answer key included."""
    session = current_session()
    session.add(
        AssessmentRow(
            assessment_id=assessment_id,
            user_id=_user_id(learner_id),
            concept_id=concept_id,
            payload=assessment.model_dump(mode="json"),
            status="issued",
        )
    )
    session.flush()


def fetch(
    assessment_id: str, learner_id: str, concept_id: str
) -> Assessment | None:
    """The assessment this submission claims to answer, if it is theirs.

    Scoped by all three of handle, user and concept. Naming somebody
    else's handle returns None rather than their questions, and the
    caller turns that into the same 404 an unknown handle gets — so
    probing for another learner's assessment cannot tell the two apart.
    """
    row = _row(assessment_id, learner_id, concept_id)
    return Assessment.model_validate(row.payload) if row is not None else None


def _row(
    assessment_id: str, learner_id: str, concept_id: str
) -> AssessmentRow | None:
    session = current_session()
    return session.scalar(
        select(AssessmentRow).where(
            AssessmentRow.assessment_id == assessment_id,
            AssessmentRow.user_id == _user_id(learner_id),
            AssessmentRow.concept_id == concept_id,
        )
    )


def recorded(
    assessment_id: str, learner_id: str, concept_id: str
) -> AssessmentSubmissionRow | None:
    """The submission already on file for this sitting, if there is one.

    Read before anything with a side effect. A row here means the
    attempt has been marked and has already moved this learner's
    mastery; the only correct response to seeing it again is what
    happened the first time.
    """
    session = current_session()
    return session.scalar(
        select(AssessmentSubmissionRow).where(
            AssessmentSubmissionRow.assessment_id == assessment_id,
            AssessmentSubmissionRow.user_id == _user_id(learner_id),
            AssessmentSubmissionRow.concept_id == concept_id,
        )
    )


def claim(
    assessment_id: str,
    learner_id: str,
    concept_id: str,
    answers: dict,
    score: float,
    understanding: str,
    adaptation_action: str,
    evidence: dict,
) -> None:
    """Record that this sitting has been answered, and what it showed.

    Called inside the transaction that also writes the learner update,
    which is what makes the two one fact. The insert is the claim: if
    another request got there first the primary key refuses this one,
    and the whole transaction — learner update included — is rolled back
    by the caller rather than being committed on top of an attempt that
    has already been counted.

    `evidence` carries the marked review, the grade and the decision.
    They are stored now, before the follow-up lesson is generated,
    precisely so that a failure afterwards still leaves a complete,
    replayable account of what the learner actually did.
    """
    session = current_session()

    # Read BEFORE adding. A query issued with a pending insert triggers
    # an autoflush, and that flush raises the unique violation from
    # inside the SELECT — past the handler below, as an IntegrityError
    # the caller never asked about rather than the replay signal this
    # function exists to produce.
    row = _row(assessment_id, learner_id, concept_id)

    # A sitting belongs to whoever the assessment was issued to, and
    # this is where that is enforced rather than assumed.
    #
    # It used to be assumed. The orchestrator fetches the assessment —
    # user-scoped — before it ever gets here, so no request could reach
    # this function with somebody else's handle. That made the property
    # true by ordering rather than by construction: anybody who claimed
    # a handle they did not own would take the submission row, whose
    # primary key is the handle, and lock its real owner out of their
    # own assessment permanently. The database now refuses it too, via
    # the composite foreign key; this refuses it first, and says why.
    if row is None:
        raise UnknownAssessment(
            "this assessment is no longer available — it may have expired "
            "when the server restarted; start the lesson again"
        )

    session.add(
        AssessmentSubmissionRow(
            assessment_id=assessment_id,
            user_id=_user_id(learner_id),
            concept_id=concept_id,
            answers=answers,
            score=score,
            understanding=understanding,
            adaptation_action=adaptation_action,
            evidence=evidence,
        )
    )
    row.status = "answered"

    try:
        session.flush()
    except IntegrityError as exc:
        raise SubmissionAlreadyRecorded(
            f"assessment {assessment_id} has already been answered"
        ) from exc


def attach_outcome(
    assessment_id: str, learner_id: str, concept_id: str, outcome: dict
) -> None:
    """Store the full response, once the follow-up teaching has settled.

    A separate transaction from the claim on purpose. Building the next
    lesson means a Gemini call and a render, and holding a database
    transaction open across either would keep a connection — and a row
    lock — for as long as a model takes to answer.

    A submission that never reaches this point keeps a null outcome,
    which is not damage: it is a sitting whose follow-up lesson did not
    arrive, and replaying it says exactly that.
    """
    row = recorded(assessment_id, learner_id, concept_id)
    if row is not None:
        row.outcome = outcome
        current_session().flush()
