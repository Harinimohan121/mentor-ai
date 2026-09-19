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
    """One pending assessment, with what it was issued for.

    The learner and concept are kept so retrieval can check that the
    assessment being marked is the one that was actually issued for this
    lesson. There is no authentication in the project yet, so this is not
    a security boundary — it is the same kind of loud failure as
    ConceptLearningContext.ensure_is_about: a mis-wired client gets an
    error instead of a learner being graded against someone else's
    questions.
    """

    learner_id: str
    concept_id: str
    assessment: Assessment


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


def reset() -> None:
    """Forget every pending assessment. Used by tests to isolate cases."""
    _pending.clear()
