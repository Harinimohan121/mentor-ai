"""Does any of it survive a restart, and can anyone read anyone else's?

The only tests in this project that need a database. They opt in
deliberately: without DATABASE_URL they skip rather than fail, so the
suite still runs on a fresh checkout, and the guard that keeps the other
files off a developer's real Supabase project is lifted here and nowhere
else.

Every test cleans up after itself, and every learner it creates is a
fresh UUID that nothing else uses. Nothing here truncates a table,
resets a schema or deletes anything it did not create.

What these ask that the unit tests cannot:

  a profile written by one process is read by another
  the mastery formula survives a round trip through PostgreSQL
  one learner's concepts do not touch another's
  a submission counted once stays counted once, across a restart
  two simultaneous submissions produce one attempt, not two
"""

import os
import sys
import threading
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import no_database  # noqa: E402

from app.config import settings  # noqa: E402
from app.models.learner import LearnerProfile  # noqa: E402
from app.models.learning import (  # noqa: E402
    AdaptationDecision,
    AnswerOption,
    Assessment,
    AssessmentQuestion,
    AssessmentResult,
)
from app.models.video import LessonVideo  # noqa: E402
from app.services import assessment_store, learner_model  # noqa: E402

SKIPPED = "no DATABASE_URL configured"


def database_available() -> bool:
    return bool(no_database.configured_url())


# --------------------------------------------------------------------------
# wiring
# --------------------------------------------------------------------------

def use_the_real_database():
    """Point this process at PostgreSQL, with the persistent stores in.

    The guard is lifted for the duration of the test file. Everything
    else in the suite leaves it installed, which is what keeps the unit
    tests honest.
    """
    from app.db import session as db_session

    settings.database_url = no_database.configured_url()
    db_session.dispose()
    db_session.configure()
    learner_model.use_store(learner_model.DatabaseLearnerStore())
    assessment_store.use_store(assessment_store.DatabaseAssessmentStore())


def forget_the_database():
    """Put the in-memory stores back, so nothing after this file writes."""
    from app.db import session as db_session

    learner_model.use_store(learner_model.InMemoryLearnerStore())
    assessment_store.use_store(assessment_store.InMemoryAssessmentStore())
    db_session.dispose()
    no_database.install()


def scope():
    from app.db.session import session_scope

    return session_scope()


def remove(user_id: str) -> None:
    """Delete exactly the rows one test created.

    Scoped to a UUID this file generated and nothing else has seen.
    Learner rows cascade to progress, misconceptions, strategies and
    history; the three tables that are not children of a learner are
    named explicitly.
    """
    import sqlalchemy as sa

    from app.db.models import (
        AssessmentRow,
        AssessmentSubmissionRow,
        Learner,
        VideoJobRow,
    )
    from app.db.session import current_session

    with scope():
        session = current_session()
        as_uuid = uuid.UUID(user_id)
        session.execute(
            sa.delete(AssessmentSubmissionRow).where(
                AssessmentSubmissionRow.user_id == as_uuid
            )
        )
        session.execute(
            sa.delete(AssessmentRow).where(AssessmentRow.user_id == as_uuid)
        )
        session.execute(
            sa.delete(VideoJobRow).where(VideoJobRow.user_id == as_uuid)
        )
        learner = session.get(Learner, as_uuid)
        if learner is not None:
            session.delete(learner)


def new_learner() -> str:
    return str(uuid.uuid4())


# --------------------------------------------------------------------------
# fixtures
# --------------------------------------------------------------------------

def concept(name: str = "Binary Search"):
    from app.models.learning import ConceptAnalysis

    return ConceptAnalysis(
        concept=name,
        difficulty="beginner",
        prerequisites=[],
        subtopics=["comparison"],
        learning_objective=f"Explain {name}.",
    )


def result(score: float, understanding: str, misconceptions=None):
    return AssessmentResult(
        score=score,
        understanding=understanding,
        misconceptions=misconceptions or [],
        feedback="Some feedback about this attempt.",
    )


def decision(action: str = "re_explain", difficulty: str = "beginner",
             target: str | None = None, style: str | None = None):
    return AdaptationDecision(
        action=action, reason="Because of how the attempt went.",
        target_misconception=target, new_explanation_style=style,
        difficulty=difficulty,
    )


def assessment_of(count: int = 2) -> Assessment:
    return Assessment(questions=[
        AssessmentQuestion(
            question=f"Question {n}?",
            options=[AnswerOption(id="A", text="Right"),
                     AnswerOption(id="B", text="Wrong")],
            correct_option_id="A",
            answer_explanation="Because A is correct.",
            type="conceptual",
            difficulty="beginner",
        )
        for n in range(1, count + 1)
    ])


def record(learner_id, concept_name, score, understanding,
           misconceptions=None, checked=None, style=None, action="re_explain",
           difficulty="beginner"):
    """One evaluated attempt, committed."""
    with scope():
        return learner_model.update_learner_from_result(
            learner_id=learner_id,
            concept=concept(concept_name),
            assessment_result=result(score, understanding, misconceptions),
            adaptation_decision=decision(action, difficulty),
            explanation_style=style,
            checked_misconceptions=checked or [],
        )


def reload(learner_id: str) -> LearnerProfile:
    """Read the learner back, from a session that knows nothing of the last."""
    with scope():
        return learner_model.get_or_create_learner(learner_id)


# --------------------------------------------------------------------------
# a learner exists, and keeps existing
# --------------------------------------------------------------------------

def test_a_new_authenticated_user_gets_a_learner_record():
    learner_id = new_learner()
    try:
        with scope():
            profile = learner_model.get_or_create_learner(learner_id)
        assert profile.learner_id == learner_id
        assert profile.current_level == "beginner"
        # Asking to be taught is not evidence of learning.
        assert profile.concept_progress == {}
        assert profile.learning_history == []

        again = reload(learner_id)
        assert again.learner_id == learner_id
    finally:
        remove(learner_id)


def test_the_same_user_gets_the_same_record():
    learner_id = new_learner()
    try:
        record(learner_id, "Binary Search", 0.8, "mastered")
        first = reload(learner_id)
        second = reload(learner_id)

        assert first.concept_progress["binary_search"].attempts == 1
        assert second.concept_progress["binary_search"].attempts == 1
    finally:
        remove(learner_id)


def test_progress_survives_a_process_that_forgets_everything():
    """The point of the whole phase.

    Everything in memory is thrown away between the write and the read
    — the stores are replaced, the engine is disposed, the connection
    pool is emptied. What comes back comes back from PostgreSQL.
    """
    learner_id = new_learner()
    try:
        record(learner_id, "Binary Search", 0.4, "struggling",
               misconceptions=["Thinks the list may be unsorted"],
               style="visual", action="re_explain")

        # As close to a restart as one process can get.
        forget_the_database()
        use_the_real_database()

        after = reload(learner_id)
        progress = after.concept_progress["binary_search"]
        assert progress.mastery_score == 0.4
        assert progress.attempts == 1
        assert [m.misconception for m in progress.misconceptions] == [
            "Thinks the list may be unsorted"
        ]
        assert progress.explanation_strategies_used == ["visual"]
        assert len(after.learning_history) == 1
        assert after.learning_history[0].concept == "Binary Search"
    finally:
        remove(learner_id)


def test_the_learner_level_persists():
    learner_id = new_learner()
    try:
        record(learner_id, "Binary Search", 0.9, "mastered",
               action="increase_difficulty", difficulty="intermediate")
        assert reload(learner_id).current_level == "intermediate"

        forget_the_database()
        use_the_real_database()
        assert reload(learner_id).current_level == "intermediate"
    finally:
        remove(learner_id)


# --------------------------------------------------------------------------
# one concept, one row
# --------------------------------------------------------------------------

def test_the_same_concept_updates_the_same_row():
    learner_id = new_learner()
    try:
        record(learner_id, "Binary Search", 0.4, "struggling")
        record(learner_id, "Binary Search", 0.8, "partial")

        after = reload(learner_id)
        assert list(after.concept_progress) == ["binary_search"]
        assert after.concept_progress["binary_search"].attempts == 2
    finally:
        remove(learner_id)


def test_a_different_concept_gets_its_own_row():
    """Struggling at one thing must not hand another thing a handicap."""
    learner_id = new_learner()
    try:
        record(learner_id, "Binary Search", 0.2, "struggling")
        record(learner_id, "Heaps", 0.9, "mastered")

        after = reload(learner_id)
        assert set(after.concept_progress) == {"binary_search", "heaps"}
        assert after.concept_progress["binary_search"].mastery_score == 0.2
        assert after.concept_progress["heaps"].mastery_score == 0.9
        assert after.concept_progress["heaps"].attempts == 1
    finally:
        remove(learner_id)


def test_a_concept_name_spelled_differently_is_still_one_row():
    learner_id = new_learner()
    try:
        record(learner_id, "Binary Search", 0.4, "struggling")
        record(learner_id, "  binary   search  ", 0.8, "partial")

        after = reload(learner_id)
        assert list(after.concept_progress) == ["binary_search"]
        assert after.concept_progress["binary_search"].attempts == 2
    finally:
        remove(learner_id)


# --------------------------------------------------------------------------
# the mastery formula, through a round trip
# --------------------------------------------------------------------------

def test_the_first_attempt_sets_mastery_to_the_score():
    learner_id = new_learner()
    try:
        record(learner_id, "Binary Search", 0.6, "partial")
        assert reload(learner_id).concept_progress[
            "binary_search"].mastery_score == 0.6
    finally:
        remove(learner_id)


def test_a_later_attempt_blends_sixty_forty():
    """0.6 * new + 0.4 * previous, clamped and rounded to four places.

    Checked against a value read back out of PostgreSQL, so a float
    column that quietly lost precision would fail here rather than in
    somebody's dissertation.
    """
    learner_id = new_learner()
    try:
        record(learner_id, "Binary Search", 0.4, "struggling")
        record(learner_id, "Binary Search", 0.9, "mastered")

        progress = reload(learner_id).concept_progress["binary_search"]
        assert progress.mastery_score == round(0.6 * 0.9 + 0.4 * 0.4, 4)
        assert progress.mastery_score == 0.7
        assert progress.attempts == 2
    finally:
        remove(learner_id)


def test_mastery_after_each_attempt_is_stored_not_recomputed():
    learner_id = new_learner()
    try:
        record(learner_id, "Binary Search", 0.4, "struggling")
        record(learner_id, "Binary Search", 0.9, "mastered")
        record(learner_id, "Binary Search", 0.2, "struggling")

        history = reload(learner_id).learning_history
        assert [h.score for h in history] == [0.4, 0.9, 0.2]
        assert [h.mastery_after_attempt for h in history] == [0.4, 0.7, 0.4]
    finally:
        remove(learner_id)


# --------------------------------------------------------------------------
# the misconception lifecycle
# --------------------------------------------------------------------------

def test_a_misconception_moves_through_its_whole_lifecycle():
    """new -> active, checked and absent -> resolved, seen again -> active."""
    learner_id = new_learner()
    held = "Thinks the list may be unsorted"
    try:
        record(learner_id, "Binary Search", 0.2, "struggling",
               misconceptions=[held])
        records = reload(learner_id).concept_progress[
            "binary_search"].misconceptions
        assert [(r.misconception, r.status) for r in records] == [(held, "active")]
        assert records[0].first_observed_attempt == 1

        # Demonstrated again: still active, still one record.
        record(learner_id, "Binary Search", 0.4, "struggling",
               misconceptions=[held])
        records = reload(learner_id).concept_progress[
            "binary_search"].misconceptions
        assert len(records) == 1
        assert records[0].status == "active"

        # Asked about, and no sign of it: resolved.
        record(learner_id, "Binary Search", 0.9, "mastered", checked=[held])
        records = reload(learner_id).concept_progress[
            "binary_search"].misconceptions
        assert records[0].status == "resolved"
        assert records[0].last_checked_attempt == 3

        # Back again: active, and still the same record.
        record(learner_id, "Binary Search", 0.3, "struggling",
               misconceptions=[held])
        records = reload(learner_id).concept_progress[
            "binary_search"].misconceptions
        assert len(records) == 1
        assert records[0].status == "active"
        assert records[0].first_observed_attempt == 1
    finally:
        remove(learner_id)


def test_silence_never_resolves_a_misconception():
    """Not being asked about something reveals nothing about it."""
    learner_id = new_learner()
    held = "Thinks the list may be unsorted"
    try:
        record(learner_id, "Binary Search", 0.2, "struggling",
               misconceptions=[held])
        record(learner_id, "Binary Search", 1.0, "mastered")  # nothing checked

        records = reload(learner_id).concept_progress[
            "binary_search"].misconceptions
        assert records[0].status == "active"
        assert records[0].last_checked_attempt is None
    finally:
        remove(learner_id)


def test_a_misconception_worded_differently_is_the_same_record():
    learner_id = new_learner()
    try:
        record(learner_id, "Binary Search", 0.2, "struggling",
               misconceptions=["Thinks the list may be unsorted"])
        record(learner_id, "Binary Search", 0.3, "struggling",
               misconceptions=["thinks the   LIST may be unsorted"])

        records = reload(learner_id).concept_progress[
            "binary_search"].misconceptions
        assert len(records) == 1, [r.misconception for r in records]
        # The first wording is what is kept for display.
        assert records[0].misconception == "Thinks the list may be unsorted"
    finally:
        remove(learner_id)


# --------------------------------------------------------------------------
# strategies and history
# --------------------------------------------------------------------------

def test_explanation_strategies_accumulate_without_duplicating():
    learner_id = new_learner()
    try:
        record(learner_id, "Binary Search", 0.4, "struggling", style="visual")
        record(learner_id, "Binary Search", 0.5, "partial", style="visual")
        record(learner_id, "Binary Search", 0.8, "mastered", style="analogy")

        used = reload(learner_id).concept_progress[
            "binary_search"].explanation_strategies_used
        assert used == ["visual", "analogy"], used
    finally:
        remove(learner_id)


def test_history_is_append_only_and_in_order():
    learner_id = new_learner()
    try:
        record(learner_id, "Binary Search", 0.4, "struggling")
        record(learner_id, "Heaps", 0.9, "mastered")
        record(learner_id, "Binary Search", 0.6, "partial")

        history = reload(learner_id).learning_history
        assert [h.concept for h in history] == [
            "Binary Search", "Heaps", "Binary Search"
        ]
        assert [h.understanding for h in history] == [
            "struggling", "mastered", "partial"
        ]
    finally:
        remove(learner_id)


def test_concept_context_reads_only_its_own_concept():
    learner_id = new_learner()
    try:
        record(learner_id, "Binary Search", 0.2, "struggling",
               misconceptions=["Thinks the list may be unsorted"])
        record(learner_id, "Heaps", 0.9, "mastered")

        with scope():
            heaps = learner_model.build_concept_context(learner_id, "heaps")
        assert heaps.previous_mastery_score == 0.9
        assert heaps.active_misconceptions == []
        assert heaps.previous_attempts == 1
    finally:
        remove(learner_id)


# --------------------------------------------------------------------------
# two learners
# --------------------------------------------------------------------------

def test_two_learners_do_not_see_each_other():
    alice, bob = new_learner(), new_learner()
    try:
        record(alice, "Binary Search", 0.9, "mastered")
        record(bob, "Binary Search", 0.1, "struggling")

        a = reload(alice).concept_progress["binary_search"]
        b = reload(bob).concept_progress["binary_search"]

        assert a.mastery_score == 0.9
        assert b.mastery_score == 0.1
        assert len(reload(alice).learning_history) == 1
        assert len(reload(bob).learning_history) == 1
    finally:
        remove(alice)
        remove(bob)


def test_one_learners_misconceptions_are_not_anothers():
    alice, bob = new_learner(), new_learner()
    try:
        record(alice, "Binary Search", 0.2, "struggling",
               misconceptions=["Alice's misunderstanding"])
        record(bob, "Binary Search", 0.2, "struggling",
               misconceptions=["Bob's misunderstanding"])

        a = reload(alice).concept_progress["binary_search"].misconceptions
        b = reload(bob).concept_progress["binary_search"].misconceptions
        assert [r.misconception for r in a] == ["Alice's misunderstanding"]
        assert [r.misconception for r in b] == ["Bob's misunderstanding"]
    finally:
        remove(alice)
        remove(bob)


def test_an_assessment_cannot_be_fetched_by_another_learner():
    """Naming somebody else's handle gets the answer 'no such thing'."""
    from app.services.assessment_store import UnknownAssessment

    alice, bob = new_learner(), new_learner()
    try:
        with scope():
            handle = assessment_store.store_assessment(
                alice, "binary_search", assessment_of(2)
            )

        with scope():
            mine = assessment_store.get_assessment(alice, "binary_search", handle)
        assert mine.questions[0].correct_option_id == "A"

        def refusal(learner, concept_id, assessment_id):
            try:
                with scope():
                    assessment_store.get_assessment(
                        learner, concept_id, assessment_id
                    )
            except UnknownAssessment as exc:
                return str(exc)
            raise AssertionError("expected a refusal")

        borrowed = refusal(bob, "binary_search", handle)
        invented = refusal(bob, "binary_search", "made-up-handle")
        wrong_concept = refusal(alice, "heaps", handle)
        assert borrowed == invented == wrong_concept
    finally:
        remove(alice)
        remove(bob)


def test_a_video_job_belongs_to_the_learner_who_asked():
    from app.db import video_job_repo

    alice, bob = new_learner(), new_learner()
    job = "a-lesson-0123456789abcdef"
    try:
        video_job_repo.record(alice, LessonVideo(
            job_id=job, status="ready", video_url=f"/videos/{job}.mp4",
            duration_seconds=12.0, has_audio=True,
        ))

        assert video_job_repo.owns(alice, job) is True
        assert video_job_repo.owns(bob, job) is False
        assert video_job_repo.find(bob, job) is None

        found = video_job_repo.find(alice, job)
        assert found.status == "ready"
        assert found.has_audio is True
    finally:
        remove(alice)
        remove(bob)


def test_no_query_can_be_pointed_at_another_learner():
    """Every read is scoped by user, checked against the statements.

    Ownership is not a property of an id being hard to guess. These
    tests prove the behaviour; this one proves the mechanism, by
    watching the SQL and insisting that every SELECT against a learner's
    tables names a user.

    The tables listed are the ones that hold per-learner state. Anything
    added to that list later has to be scoped too, or this fails.
    """
    import sqlalchemy as sa

    from app.db.session import engine

    scoped = {"learners", "concept_progress", "misconceptions",
              "explanation_strategies", "learning_history",
              "assessments", "assessment_submissions", "video_jobs"}

    seen: list[str] = []

    def watch(conn, cursor, statement, parameters, context, executemany):
        seen.append(" ".join(statement.split()).lower())

    sa.event.listen(engine(), "before_cursor_execute", watch)
    learner_id = new_learner()
    try:
        record(learner_id, "Binary Search", 0.4, "struggling",
               misconceptions=["a misunderstanding"])
        seen.clear()

        with scope():
            learner_model.get_or_create_learner(learner_id)
            learner_model.build_concept_context(learner_id, "binary_search")
            learner_model.build_learner_context(learner_id)

        selects = [q for q in seen if q.startswith("select")]
        assert selects, "no queries were observed"

        for query in selects:
            touched = {table for table in scoped if table in query}
            if not touched:
                continue
            assert "user_id" in query or "learners.user_id" in query, (
                f"a read of {touched} names no user: {query[:160]}"
            )
    finally:
        sa.event.remove(engine(), "before_cursor_execute", watch)
        remove(learner_id)


def test_one_learners_rows_are_invisible_to_another_at_every_table():
    """User B cannot reach a single row of User A's, by any id they hold.

    Walks each per-learner table with B's identity and A's ids. There is
    no path that returns a row, because the id alone is never the key.
    """
    import sqlalchemy as sa

    from app.db.models import (
        AssessmentRow,
        AssessmentSubmissionRow,
        ConceptProgressRow,
        Learner,
        LearningHistoryRow,
        MisconceptionRow,
    )
    from app.db.session import current_session

    alice, bob = new_learner(), new_learner()
    try:
        record(alice, "Binary Search", 0.4, "struggling",
               misconceptions=["a misunderstanding"], style="visual")
        handle = issued(alice)
        with scope():
            claim(alice, handle)

        with scope():
            session = current_session()
            bob_uuid = uuid.UUID(bob)

            # The learner row itself.
            assert session.get(Learner, bob_uuid) is None

            # Progress, by A's concept id under B's identity.
            assert session.scalar(
                sa.select(ConceptProgressRow).where(
                    ConceptProgressRow.user_id == bob_uuid,
                    ConceptProgressRow.concept_id == "binary_search",
                )
            ) is None

            # History, misconceptions, assessments, submissions.
            for model in (LearningHistoryRow, MisconceptionRow):
                assert session.scalar(
                    sa.select(sa.func.count()).select_from(model)
                    .where(model.user_id == bob_uuid)
                ) == 0, model.__name__

            assert session.scalar(
                sa.select(AssessmentRow).where(
                    AssessmentRow.assessment_id == handle,
                    AssessmentRow.user_id == bob_uuid,
                )
            ) is None

            assert session.scalar(
                sa.select(AssessmentSubmissionRow).where(
                    AssessmentSubmissionRow.assessment_id == handle,
                    AssessmentSubmissionRow.user_id == bob_uuid,
                )
            ) is None

        # And through the service layer, which is what a route reaches.
        with scope():
            assert learner_model.build_concept_context(bob, "binary_search") is None
            bobs = learner_model.get_or_create_learner(bob)
        assert bobs.concept_progress == {}
        assert bobs.learning_history == []
    finally:
        remove(alice)
        remove(bob)


def test_another_learner_cannot_claim_a_submission_against_a_borrowed_handle():
    """Not just reading: B must not be able to WRITE against A's sitting.

    This is the regression test for a real defect. The submission row's
    primary key is the assessment handle, so whoever inserts it owns it
    — and the row used to be insertable by anybody, because the only
    thing keeping a stranger away was that the orchestrator happened to
    fetch the (user-scoped) assessment first. Reaching the claim with
    somebody else's handle took their row and locked them out of their
    own assessment permanently.

    Refused twice now: by the repository, which checks ownership before
    inserting, and by the composite foreign key, which will not let a
    submission name an assessment issued to a different user.
    """
    from app.services.assessment_store import UnknownAssessment

    alice, bob = new_learner(), new_learner()
    try:
        handle = issued(alice)

        try:
            with scope():
                claim(bob, handle)
        except UnknownAssessment:
            pass
        else:
            raise AssertionError("another learner claimed A's sitting")

        with scope():
            assert assessment_store.recorded_submission(
                alice, "binary_search", handle
            ) is None, "another learner settled A's sitting"

        # And A is not locked out of their own assessment.
        with scope():
            claim(alice, handle)
        with scope():
            assert assessment_store.recorded_submission(
                alice, "binary_search", handle
            ) is not None
    finally:
        remove(alice)
        remove(bob)


def test_the_database_itself_refuses_a_borrowed_handle():
    """Not only the repository check — the schema says no as well.

    Defence in depth, and the layer that survives a refactor of the one
    above it. Written against the raw table so it cannot be satisfied by
    the application code being careful.
    """
    import sqlalchemy as sa

    from app.db.models import AssessmentSubmissionRow
    from app.db.session import current_session

    alice, bob = new_learner(), new_learner()
    try:
        handle = issued(alice)

        try:
            with scope():
                session = current_session()
                session.add(
                    AssessmentSubmissionRow(
                        assessment_id=handle,
                        user_id=uuid.UUID(bob),
                        concept_id="binary_search",
                        answers={}, score=1.0, understanding="mastered",
                        adaptation_action="move_to_next", evidence={},
                    )
                )
                session.flush()
        except sa.exc.IntegrityError:
            pass
        else:
            raise AssertionError("the foreign key allowed a borrowed handle")
    finally:
        remove(alice)
        remove(bob)


def test_a_video_job_row_is_reachable_only_by_its_own_owner():
    """Metadata stays private even though the finished file is not."""
    from app.db import video_job_repo

    alice, bob = new_learner(), new_learner()
    job = "a-shared-lesson-0123456789abcdef"
    try:
        video_job_repo.record(alice, LessonVideo(
            job_id=job, status="failed",
            error="The video for this lesson could not be prepared.",
        ))

        assert video_job_repo.find(bob, job) is None
        assert video_job_repo.owns(bob, job) is False

        # Even the failure reason — which says something about A's
        # render — is not readable by B.
        mine = video_job_repo.find(alice, job)
        assert mine is not None and mine.error

        # Two learners CAN share one job id, and then each has a row.
        video_job_repo.record(bob, LessonVideo(
            job_id=job, status="ready", video_url=f"/videos/{job}.mp4"))
        assert video_job_repo.find(alice, job).status == "failed"
        assert video_job_repo.find(bob, job).status == "ready"
    finally:
        remove(alice)
        remove(bob)


# --------------------------------------------------------------------------
# idempotency
# --------------------------------------------------------------------------

def claim(learner_id: str, handle: str, score: float = 0.5) -> None:
    assessment_store.claim_submission(
        learner_id=learner_id,
        concept_id="binary_search",
        assessment_id=handle,
        answers={"assessment_id": handle, "answers": []},
        score=score,
        understanding="partial",
        adaptation_action="re_explain",
        evidence={"review": {}, "result": {}, "decision": {}},
    )


def issued(learner_id: str) -> str:
    with scope():
        return assessment_store.store_assessment(
            learner_id, "binary_search", assessment_of(2)
        )


def test_a_sitting_can_only_be_claimed_once():
    from app.services.assessment_store import (
        SubmissionAlreadyRecorded as AlreadyRecorded,
    )

    learner_id = new_learner()
    try:
        handle = issued(learner_id)
        with scope():
            claim(learner_id, handle)

        try:
            with scope():
                claim(learner_id, handle)
        except AlreadyRecorded:
            pass
        else:
            raise AssertionError("a second claim was accepted")
    finally:
        remove(learner_id)


def test_a_claim_and_a_learner_update_commit_together():
    """One transaction, so neither can land without the other.

    The failure this prevents is the one that motivated the whole
    design: mastery that moved with no record saying it did, which a
    retry would then move again.
    """
    from app.services.assessment_store import (
        SubmissionAlreadyRecorded as AlreadyRecorded,
    )

    learner_id = new_learner()
    try:
        handle = issued(learner_id)
        with scope():
            learner_model.update_learner_from_result(
                learner_id=learner_id, concept=concept(),
                assessment_result=result(0.5, "partial"),
                adaptation_decision=decision(),
            )
            claim(learner_id, handle)

        assert reload(learner_id).concept_progress["binary_search"].attempts == 1

        # A second attempt at the same sitting: the claim loses, and the
        # learner update that shared its transaction is rolled back with it.
        try:
            with scope():
                learner_model.update_learner_from_result(
                    learner_id=learner_id, concept=concept(),
                    assessment_result=result(0.9, "mastered"),
                    adaptation_decision=decision(),
                )
                claim(learner_id, handle)
        except AlreadyRecorded:
            pass
        else:
            raise AssertionError("a second claim was accepted")

        after = reload(learner_id).concept_progress["binary_search"]
        assert after.attempts == 1, "the rolled-back update was committed"
        assert after.mastery_score == 0.5
        assert len(reload(learner_id).learning_history) == 1
    finally:
        remove(learner_id)


def test_idempotency_survives_a_restart():
    """The reason this is a table and not a dictionary."""
    from app.services.assessment_store import (
        SubmissionAlreadyRecorded as AlreadyRecorded,
    )

    learner_id = new_learner()
    try:
        handle = issued(learner_id)
        with scope():
            learner_model.update_learner_from_result(
                learner_id=learner_id, concept=concept(),
                assessment_result=result(0.5, "partial"),
                adaptation_decision=decision(),
            )
            claim(learner_id, handle)
            assessment_store.complete_submission(
                learner_id, "binary_search", handle, {"next_lesson": {
                    "status": "not_required", "reason": None}},
            )

        forget_the_database()
        use_the_real_database()

        with scope():
            found = assessment_store.recorded_submission(
                learner_id, "binary_search", handle
            )
        assert found is not None, "the process forgot a committed submission"
        assert found.outcome == {
            "next_lesson": {"status": "not_required", "reason": None}
        }

        try:
            with scope():
                claim(learner_id, handle)
        except AlreadyRecorded:
            pass
        else:
            raise AssertionError("a restart reopened a settled sitting")

        assert reload(learner_id).concept_progress["binary_search"].attempts == 1
    finally:
        remove(learner_id)


def test_a_submission_with_no_outcome_is_still_a_submission():
    """A request that died before building the follow-up lesson.

    The attempt is committed and must not be marked again; what is
    missing is only the teaching that was going to come after it.
    """
    learner_id = new_learner()
    try:
        handle = issued(learner_id)
        with scope():
            claim(learner_id, handle)

        with scope():
            found = assessment_store.recorded_submission(
                learner_id, "binary_search", handle
            )
        assert found is not None
        assert found.outcome is None
        assert found.evidence == {"review": {}, "result": {}, "decision": {}}
    finally:
        remove(learner_id)


def test_two_simultaneous_submissions_record_one_attempt():
    """Concurrency, decided by the database rather than by timing.

    Both threads mark, both try to claim, and the primary key lets
    exactly one through. The loser's learner update is rolled back with
    its claim, so the attempt is counted once however the race goes.
    """
    from app.db.session import session_scope
    from app.services.assessment_store import (
        SubmissionAlreadyRecorded as AlreadyRecorded,
    )

    learner_id = new_learner()
    try:
        handle = issued(learner_id)
        outcomes: list[str] = []
        barrier = threading.Barrier(2)

        def submit():
            barrier.wait()
            try:
                with session_scope():
                    learner_model.update_learner_from_result(
                        learner_id=learner_id, concept=concept(),
                        assessment_result=result(0.5, "partial"),
                        adaptation_decision=decision(),
                    )
                    claim(learner_id, handle)
                outcomes.append("claimed")
            except AlreadyRecorded:
                outcomes.append("replayed")
            except Exception as exc:  # noqa: BLE001
                outcomes.append(f"error:{type(exc).__name__}")

        threads = [threading.Thread(target=submit) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert outcomes.count("claimed") == 1, outcomes
        assert reload(learner_id).concept_progress["binary_search"].attempts == 1
        assert len(reload(learner_id).learning_history) == 1
    finally:
        remove(learner_id)


def test_a_learn_that_fails_upstream_leaves_no_rows_behind():
    """Against real PostgreSQL: a Gemini timeout costs nothing but time.

    The assessment call is made to time out exactly as the live 504 did.
    What may exist afterwards is an empty learner row — requesting a
    lesson creates the profile, and an empty profile is not evidence of
    anything. What must not exist is an assessment, a video job, progress
    or history for a lesson the learner never received.
    """
    import sqlalchemy as sa

    import test_reliability as harness
    from app.db.models import (
        AssessmentRow,
        ConceptProgressRow,
        LearningHistoryRow,
        VideoJobRow,
    )
    from app.db.session import current_session
    from app.models.video import LessonVideo
    from app.orchestration import orchestrator
    from app.services import lesson_video, video_jobs
    from app.services.llm_errors import LLMFailure
    from app.services.video_storage import video_id_for

    learner_id = new_learner()
    harness.install_stubs()
    # The real job runner and the real ownership write, with only the
    # encode replaced — so a job, if one were requested, would really
    # reach the video_jobs table.
    orchestrator.request_lesson_video = lesson_video.request_lesson_video
    runner = video_jobs.use_jobs(video_jobs.InlineVideoJobs())
    real_build = lesson_video.build_lesson_video
    lesson_video.build_lesson_video = lambda built, config=None: LessonVideo(
        job_id=video_id_for(built), status="ready",
        video_url=f"/videos/{video_id_for(built)}.mp4")

    def timed_out(*args, **kwargs):
        raise LLMFailure("temporary", "the model did not answer in time", 504)

    orchestrator.create_assessment = timed_out
    try:
        try:
            orchestrator.build_learning_session(learner_id, "binary search")
        except LLMFailure:
            pass
        else:
            raise AssertionError("the timeout did not fail /learn")

        with scope():
            session = current_session()
            user = uuid.UUID(learner_id)

            def count(model):
                return session.scalar(
                    sa.select(sa.func.count()).select_from(model)
                    .where(model.user_id == user))

            assert count(AssessmentRow) == 0, "an assessment was stored"
            assert count(VideoJobRow) == 0, "a video job was recorded"
            assert count(ConceptProgressRow) == 0, "progress was recorded"
            assert count(LearningHistoryRow) == 0, "history was recorded"
    finally:
        lesson_video.build_lesson_video = real_build
        video_jobs.use_jobs(runner)
        remove(learner_id)


# --------------------------------------------------------------------------
# the profile page reads PostgreSQL, and only the caller's rows
# --------------------------------------------------------------------------

def profile_of(learner_id: str) -> dict:
    import authenticated

    client = authenticated.sign_in(authenticated.user(learner_id))
    try:
        response = client.get("/profile")
        assert response.status_code == 200, response.text
        return response.json()
    finally:
        authenticated.sign_out()


def test_the_profile_shows_exactly_what_postgresql_holds():
    import sqlalchemy as sa

    from app.db.models import ConceptProgressRow
    from app.db.session import current_session

    learner_id = new_learner()
    try:
        record(learner_id, "Binary Search", 0.5, "partial")
        record(learner_id, "Binary Search", 1.0, "mastered")
        record(learner_id, "Linked Lists", 0.25, "struggling")

        with scope():
            rows = {
                row.concept: (row.mastery_score, row.attempts)
                for row in current_session().scalars(
                    sa.select(ConceptProgressRow).where(
                        ConceptProgressRow.user_id == uuid.UUID(learner_id)
                    )
                )
            }

        shown = {
            c["concept"]: (c["mastery_score"], c["attempts"])
            for c in profile_of(learner_id)["concepts"]
        }
        assert shown == rows, (shown, rows)
        # And the stored value is the learner model's blend, 0.6*1.0 + 0.4*0.5.
        assert shown["Binary Search"] == (0.8, 2)
    finally:
        remove(learner_id)


def test_the_profile_changes_when_postgresql_does():
    """No cached copy: the next read reflects the next attempt."""
    learner_id = new_learner()
    try:
        record(learner_id, "Stacks", 0.4, "struggling")
        before = profile_of(learner_id)["concepts"][0]["mastery_score"]
        record(learner_id, "Stacks", 0.9, "mastered")
        after = profile_of(learner_id)["concepts"][0]["mastery_score"]
        assert before == 0.4
        assert after == round(0.6 * 0.9 + 0.4 * 0.4, 4)
    finally:
        remove(learner_id)


def test_one_learners_profile_never_shows_anothers_rows():
    first, second = new_learner(), new_learner()
    try:
        record(first, "Graphs", 0.9, "mastered")
        record(second, "Queues", 0.6, "partial")
        assert [c["concept"] for c in profile_of(first)["concepts"]] == ["Graphs"]
        assert [c["concept"] for c in profile_of(second)["concepts"]] == ["Queues"]
    finally:
        remove(first)
        remove(second)


def test_reading_an_empty_profile_writes_no_row():
    from app.db.models import Learner
    from app.db.session import current_session

    learner_id = new_learner()
    try:
        body = profile_of(learner_id)
        assert body["concepts"] == []
        with scope():
            assert current_session().get(Learner, uuid.UUID(learner_id)) is None, (
                "looking at a profile created a learner row")
    finally:
        remove(learner_id)


def test_a_lesson_abandoned_midway_leaves_no_assessment_row():
    """A cancelled learning job stops before it stores anything."""
    import sqlalchemy as sa

    import test_reliability as harness
    from app.db.models import AssessmentRow, VideoJobRow
    from app.db.session import current_session
    from app.orchestration import orchestrator
    from app.services.learning_jobs import LearningCancelled

    learner_id = new_learner()
    harness.install_stubs()

    def stop_before_assessing(name):
        if name == "assessing":
            raise LearningCancelled(name)

    try:
        try:
            orchestrator.build_learning_session(
                learner_id, "binary search", on_stage=stop_before_assessing
            )
        except LearningCancelled:
            pass
        else:
            raise AssertionError("the pipeline did not stop")

        with scope():
            session = current_session()
            user = uuid.UUID(learner_id)
            for model in (AssessmentRow, VideoJobRow):
                count = session.scalar(
                    sa.select(sa.func.count()).select_from(model)
                    .where(model.user_id == user))
                assert count == 0, f"{model.__tablename__} has a row"
    finally:
        remove(learner_id)


# --------------------------------------------------------------------------
# the guard itself
# --------------------------------------------------------------------------

def test_the_rest_of_the_suite_cannot_reach_this_database():
    """The guard other test files install, asserted rather than assumed."""
    no_database.install()
    try:
        from app.db.session import is_configured

        assert is_configured() is False
    finally:
        use_the_real_database()


if __name__ == "__main__":
    from no_database import install as close_database
    from no_gemini import install as close_gemini

    close_gemini()
    close_database()

    if not database_available():
        print(f"SKIPPED — {SKIPPED}")
        print("\n0/0 passed")
        sys.exit(0)

    use_the_real_database()

    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failures = 0
    try:
        for test in tests:
            try:
                test()
            except AssertionError as exc:
                failures += 1
                print(f"[FAIL] {test.__name__}\n       {exc}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(
                    f"[ERROR] {test.__name__}\n        "
                    f"{type(exc).__name__}: {exc}"
                )
            else:
                print(f"[PASS] {test.__name__}")
    finally:
        forget_the_database()

    print(f"\n{len(tests) - failures}/{len(tests)} passed")
    sys.exit(1 if failures else 0)
