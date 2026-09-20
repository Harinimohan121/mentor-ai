"""Where a generated assessment waits while the learner answers it.

This exists for one reason: the answer key must not reach the browser.

Everything else about a request is stateless — the client is handed the
concept, plan and visual explanation, and hands them straight back — and
that works because none of it is secret. An assessment is different. Send
the correct option ids to the browser so the client can return them for
marking, and the answers are in the page for anyone who opens developer
tools. So the full assessment stays here and the browser gets an opaque
handle instead.

In-memory only, exactly like the learner model: restarting the server
forgets every pending assessment, and the learner is told to start again
rather than being graded against something that no longer exists. No
database, and nothing here is persistent state a learner accumulates —
the learner model owns that.
"""

from uuid import uuid4

from pydantic import BaseModel

from app.models.learning import Assessment


class UnknownAssessment(ValueError):
    """No stored assessment matches this handle, learner and concept."""


class _StoredAssessment(BaseModel):
    """One issued assessment: what it was issued for, and how it went.

    The learner and concept are kept so retrieval can check that the
    assessment being marked is the one that was actually issued for this
    lesson. There is no authentication in the project yet, so this is not
    a security boundary — it is the same kind of loud failure as
    ConceptLearningContext.ensure_is_about: a mis-wired client gets an
    error instead of a learner being graded against someone else's
    questions.

    `outcome` is what makes a submission idempotent. An assessment is
    answered once; the handle it was issued under is the identity of that
    sitting, so once an outcome is recorded against it, submitting again
    replays that outcome rather than marking a second attempt. This
    matters because the learner model is committed mid-flow: a request
    that fails afterwards has still recorded the attempt, and a client
    retrying it must not record another.
    """

    learner_id: str
    concept_id: str
    assessment: Assessment
    # Deliberately untyped here. Holding AdaptationOutcome would make
    # this module import the learning contracts it is storing for, and
    # nothing in it reads the value — it is handed back exactly as it
    # was given.
    outcome: object | None = None

    model_config = {"arbitrary_types_allowed": True}


_pending: dict[str, _StoredAssessment] = {}


def store_assessment(
    learner_id: str, concept_id: str, assessment: Assessment
) -> str:
    """Keep an assessment server-side and return the handle for it.

    The handle is random rather than derived from the learner or concept,
    so it reveals nothing and cannot be guessed at from a page's contents.
    """
    assessment_id = uuid4().hex
    _pending[assessment_id] = _StoredAssessment(
        learner_id=learner_id,
        concept_id=concept_id,
        assessment=assessment,
    )
    return assessment_id


def get_assessment(
    learner_id: str, concept_id: str, assessment_id: str
) -> Assessment:
    """Retrieve the assessment this submission is answering.

    Raises unless the handle exists and was issued to this learner for
    this concept. A missing handle is the ordinary case after a server
    restart; a mismatched one means the client wired a submission to the
    wrong lesson, and marking it would produce evidence about a concept
    the learner was never asked about.
    """
    stored = _pending.get(assessment_id)
    if stored is None:
        raise UnknownAssessment(
            "this assessment is no longer available — it may have expired "
            "when the server restarted; start the lesson again"
        )
    if stored.learner_id != learner_id or stored.concept_id != concept_id:
        raise UnknownAssessment(
            f"assessment {assessment_id} was issued for "
            f"{stored.concept_id!r} to another learner or concept, and "
            "must not be marked against this one"
        )
    return stored.assessment


def recorded_outcome(learner_id: str, concept_id: str, assessment_id: str):
    """What this sitting produced last time, or None if it is unanswered.

    Checked before anything is marked. A handle with an outcome against
    it has already been graded and already moved the learner's mastery,
    so the only correct response to seeing it again is the answer given
    the first time.
    """
    stored = _pending.get(assessment_id)
    if stored is None:
        return None
    if stored.learner_id != learner_id or stored.concept_id != concept_id:
        return None
    return stored.outcome


def record_outcome(assessment_id: str, outcome) -> None:
    """Remember what this sitting produced, so a retry replays it.

    Called once the learner model has been committed — not once the
    whole request has succeeded. The attempt is what must not happen
    twice, and by this point it has happened.
    """
    stored = _pending.get(assessment_id)
    if stored is not None:
        stored.outcome = outcome


def reset() -> None:
    """Forget every pending assessment. Used by tests to isolate cases."""
    _pending.clear()
