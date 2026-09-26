"""Where a generated assessment waits, and the record that it was answered.

Two jobs that have always lived together, for the same reason: both are
about a sitting, and a sitting is identified by the handle the learner
was given.

The first is why this module exists. The answer key must not reach the
browser. Everything else about a request is stateless — the client is
handed the concept, plan and visual explanation and hands them straight
back — and that works because none of it is secret. An assessment is
different, so the full thing stays here and the browser gets an opaque
handle.

The second is idempotency. An assessment is answered once. The learner
model is committed part-way through a submission, so a request that
fails afterwards has still recorded the attempt, and a client retrying
it must not record another. The handle is the claim: once a submission
is on file against it, submitting again replays rather than marks.

Two stores, chosen by whether a database is configured. Both behave
identically from the outside, including the JSON round-trip — an
outcome is stored and returned as plain data either way, so the replay
path a restart exercises is the same path the tests exercise.
"""

from __future__ import annotations

from typing import Protocol
from uuid import uuid4

from pydantic import BaseModel

from app.models.learning import Assessment


class UnknownAssessment(ValueError):
    """No stored assessment matches this handle, learner and concept."""


class SubmissionAlreadyRecorded(RuntimeError):
    """Another transaction claimed this sitting first. Replay instead."""


class RecordedSubmission(BaseModel):
    """What is on file about a sitting that has already been answered.

    The two payloads are written at different moments and mean different
    things, which is the whole point of keeping them apart:

      evidence  the marked review, the grade and the decision — what the
                attempt itself produced. Written in the same transaction
                as the learner update, because they are one fact.
      outcome   the full response, follow-up lesson included. Written
                afterwards, because building it needs Gemini and a
                render and must not hold a transaction open.

    A record with evidence and no outcome is therefore not damaged. It
    is a sitting whose follow-up teaching never arrived, and replaying
    it says exactly that.
    """

    evidence: dict
    outcome: dict | None = None


class AssessmentStore(Protocol):
    """Somewhere a sitting can be kept, found, claimed and completed."""

    def put(
        self, assessment_id: str, learner_id: str, concept_id: str,
        assessment: Assessment,
    ) -> None:
        ...

    def find(
        self, learner_id: str, concept_id: str, assessment_id: str
    ) -> Assessment | None:
        ...

    def recorded(
        self, learner_id: str, concept_id: str, assessment_id: str
    ) -> RecordedSubmission | None:
        ...

    def claim(
        self, learner_id: str, concept_id: str, assessment_id: str,
        answers: dict, score: float, understanding: str,
        adaptation_action: str, evidence: dict,
    ) -> None:
        ...

    def complete(
        self, learner_id: str, concept_id: str, assessment_id: str,
        outcome: dict,
    ) -> None:
        ...


class _Held(BaseModel):
    """One issued assessment in memory, and how it went."""

    learner_id: str
    concept_id: str
    assessment: Assessment
    submission: RecordedSubmission | None = None


class InMemoryAssessmentStore:
    """A dictionary. What the project ran on before there was a database.

    Still the default, and still what the test suite uses: a rule about
    marking should be checkable without a connection string. Its one
    honest limitation is the one that motivated the database — restart
    the process and every pending assessment is gone, so a learner
    mid-sitting is told to start again rather than graded against
    questions that no longer exist.
    """

    def __init__(self) -> None:
        self._held: dict[str, _Held] = {}

    def put(self, assessment_id, learner_id, concept_id, assessment) -> None:
        self._held[assessment_id] = _Held(
            learner_id=learner_id,
            concept_id=concept_id,
            assessment=assessment,
        )

    def _owned(self, learner_id, concept_id, assessment_id) -> _Held | None:
        held = self._held.get(assessment_id)
        if held is None:
            return None
        if held.learner_id != learner_id or held.concept_id != concept_id:
            return None
        return held

    def find(self, learner_id, concept_id, assessment_id):
        held = self._owned(learner_id, concept_id, assessment_id)
        return held.assessment if held else None

    def recorded(self, learner_id, concept_id, assessment_id):
        held = self._owned(learner_id, concept_id, assessment_id)
        return held.submission if held else None

    def claim(
        self, learner_id, concept_id, assessment_id, answers, score,
        understanding, adaptation_action, evidence,
    ) -> None:
        held = self._owned(learner_id, concept_id, assessment_id)
        if held is None:
            raise UnknownAssessment(f"no such assessment {assessment_id}")
        if held.submission is not None:
            raise SubmissionAlreadyRecorded(
                f"assessment {assessment_id} has already been answered"
            )
        held.submission = RecordedSubmission(evidence=evidence)

    def complete(self, learner_id, concept_id, assessment_id, outcome) -> None:
        held = self._owned(learner_id, concept_id, assessment_id)
        if held is not None and held.submission is not None:
            held.submission.outcome = outcome

    def clear(self) -> None:
        self._held.clear()


class DatabaseAssessmentStore:
    """PostgreSQL, through the assessment repository.

    The reason the whole store became pluggable. In memory, idempotency
    held for exactly as long as the process did; here the primary key on
    the submission row is the claim, so two concurrent submissions
    cannot both win and a restart between them does not reopen the
    question.
    """

    def put(self, assessment_id, learner_id, concept_id, assessment) -> None:
        from app.db import assessment_repo

        assessment_repo.store(assessment_id, learner_id, concept_id, assessment)

    def find(self, learner_id, concept_id, assessment_id):
        from app.db import assessment_repo

        return assessment_repo.fetch(assessment_id, learner_id, concept_id)

    def recorded(self, learner_id, concept_id, assessment_id):
        from app.db import assessment_repo

        row = assessment_repo.recorded(assessment_id, learner_id, concept_id)
        if row is None:
            return None
        return RecordedSubmission(evidence=row.evidence, outcome=row.outcome)

    def claim(
        self, learner_id, concept_id, assessment_id, answers, score,
        understanding, adaptation_action, evidence,
    ) -> None:
        from app.db import assessment_repo
        from app.db.assessment_repo import (
            SubmissionAlreadyRecorded as RepoAlreadyRecorded,
        )
        from app.db.assessment_repo import UnknownAssessment as RepoUnknown

        try:
            assessment_repo.claim(
                assessment_id=assessment_id,
                learner_id=learner_id,
                concept_id=concept_id,
                answers=answers,
                score=score,
                understanding=understanding,
                adaptation_action=adaptation_action,
                evidence=evidence,
            )
        except RepoUnknown as exc:
            raise UnknownAssessment(str(exc)) from exc
        except RepoAlreadyRecorded as exc:
            raise SubmissionAlreadyRecorded(str(exc)) from exc

    def complete(self, learner_id, concept_id, assessment_id, outcome) -> None:
        from app.db import assessment_repo

        assessment_repo.attach_outcome(
            assessment_id, learner_id, concept_id, outcome
        )


store: AssessmentStore = InMemoryAssessmentStore()


def use_store(replacement: AssessmentStore) -> AssessmentStore:
    """Install a different store. Returns the previous one."""
    global store
    previous, store = store, replacement
    return previous


def store_assessment(
    learner_id: str, concept_id: str, assessment: Assessment
) -> str:
    """Keep an assessment server-side and return the handle for it.

    The handle is random rather than derived from the learner or concept,
    so it reveals nothing and cannot be guessed at from a page's contents.
    """
    assessment_id = uuid4().hex
    store.put(assessment_id, learner_id, concept_id, assessment)
    return assessment_id


def get_assessment(
    learner_id: str, concept_id: str, assessment_id: str
) -> Assessment:
    """Retrieve the assessment this submission is answering.

    Raises unless the handle exists and was issued to this learner for
    this concept. Now that identity comes from a verified token, the
    learner check is a real access-control boundary rather than the
    wiring check it was before: naming somebody else's handle gets the
    same refusal as naming one that never existed, so the two cannot be
    told apart by probing.
    """
    found = store.find(learner_id, concept_id, assessment_id)
    if found is None:
        raise UnknownAssessment(
            "this assessment is no longer available — it may have expired "
            "when the server restarted; start the lesson again"
        )
    return found


def recorded_submission(
    learner_id: str, concept_id: str, assessment_id: str
) -> RecordedSubmission | None:
    """What this sitting produced last time, or None if it is unanswered.

    Checked before anything is marked. A record here means the attempt
    has already been graded and has already moved this learner's
    mastery, so the only correct response to seeing it again is what
    happened the first time.
    """
    return store.recorded(learner_id, concept_id, assessment_id)


def claim_submission(
    learner_id: str,
    concept_id: str,
    assessment_id: str,
    answers: dict,
    score: float,
    understanding: str,
    adaptation_action: str,
    evidence: dict,
) -> None:
    """Record that this sitting has been answered, and what it showed.

    Called inside the transaction that also writes the learner update,
    which is what makes the two one fact. Raises
    SubmissionAlreadyRecorded if another request got there first — and
    because that happens inside the shared transaction, the caller's
    learner update is rolled back with it rather than landing on top of
    an attempt that has already been counted.
    """
    store.claim(
        learner_id, concept_id, assessment_id, answers, score,
        understanding, adaptation_action, evidence,
    )


def complete_submission(
    learner_id: str, concept_id: str, assessment_id: str, outcome: dict
) -> None:
    """Attach the full response, once the follow-up teaching has settled."""
    store.complete(learner_id, concept_id, assessment_id, outcome)


def reset() -> None:
    """Forget every pending assessment. Used by tests to isolate cases.

    Only meaningful for the in-memory store; against a database this
    would mean deleting real learners' sittings, so it does nothing.
    """
    if isinstance(store, InMemoryAssessmentStore):
        store.clear()
