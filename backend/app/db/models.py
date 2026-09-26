"""The tables, and what each one is the authority for.

These mirror the Pydantic models in app/models/learner.py rather than
replacing them. The Pydantic models remain the contract the learner
model and the agents work with; these are how that state survives a
restart. Keeping them apart means the mastery formula and the
misconception lifecycle are still plain Python over plain objects, and
can still be tested without a database.

Two rules run through every table here:

  Every row belongs to an authenticated user. `user_id` is the Supabase
  Auth UUID, and every query the application makes is scoped to it. A
  row is never reachable by naming its own id alone.

  Identity comes from the token, not the request body. Nothing here
  stores a learner id the browser chose, because the browser no longer
  chooses one.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


class TimestampMixin:
    """created_at / updated_at, maintained by the database.

    Server-side defaults rather than Python ones, so a row written by a
    migration, a psql session or a future service still gets a sensible
    timestamp instead of a null.
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class Learner(Base, TimestampMixin):
    """One authenticated person, and the one thing Mentor tracks globally.

    The primary key IS the Supabase Auth user id. There is deliberately
    no second identifier: a learner row cannot exist for somebody who
    is not an authenticated user, and no request can name a learner that
    the token did not.

    `current_level` is the only learner-wide state. Everything a learner
    knows about a particular concept lives in concept_progress, which is
    what keeps Binary Search evidence out of a Heaps lesson.
    """

    __tablename__ = "learners"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True
    )
    current_level: Mapped[str] = mapped_column(
        String(16), nullable=False, default="beginner"
    )

    __table_args__ = (
        CheckConstraint(
            "current_level in ('beginner','intermediate','advanced')",
            name="ck_learners_level",
        ),
    )

    concept_progress: Mapped[list[ConceptProgressRow]] = relationship(
        back_populates="learner",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    history: Mapped[list[LearningHistoryRow]] = relationship(
        back_populates="learner",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="LearningHistoryRow.created_at, LearningHistoryRow.id",
    )


class ConceptProgressRow(Base, TimestampMixin):
    """How one learner is doing on one concept.

    The unique constraint is the point of this table. `(user_id,
    concept_id)` names exactly one row, so a learner returning to Binary
    Search updates the record they already have rather than starting a
    second one — and Heaps gets its own row, untouched by it.
    """

    __tablename__ = "concept_progress"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("learners.user_id", ondelete="CASCADE"), nullable=False
    )
    concept_id: Mapped[str] = mapped_column(String(128), nullable=False)
    concept: Mapped[str] = mapped_column(Text, nullable=False)
    mastery_score: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("user_id", "concept_id", name="uq_progress_user_concept"),
        CheckConstraint(
            "mastery_score >= 0 and mastery_score <= 1",
            name="ck_progress_mastery_range",
        ),
        CheckConstraint("attempts >= 0", name="ck_progress_attempts"),
    )

    learner: Mapped[Learner] = relationship(back_populates="concept_progress")
    misconceptions: Mapped[list[MisconceptionRow]] = relationship(
        back_populates="progress",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="MisconceptionRow.first_observed_attempt, MisconceptionRow.id",
    )
    strategies: Mapped[list[ExplanationStrategyRow]] = relationship(
        back_populates="progress",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="ExplanationStrategyRow.used_at, ExplanationStrategyRow.id",
    )


class MisconceptionRow(Base, TimestampMixin):
    """One misunderstanding, and what the evidence currently says about it.

    Deliberately not a single string. The learner model distinguishes a
    misconception that was demonstrated from one that a targeted question
    later found no sign of, and it records which attempt each of those
    happened on — flattening that to a list of strings would throw away
    the difference between "resolved" and "never asked about again",
    which is the distinction the whole lifecycle rests on.
    """

    __tablename__ = "misconceptions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("learners.user_id", ondelete="CASCADE"), nullable=False
    )
    progress_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("concept_progress.id", ondelete="CASCADE"), nullable=False
    )
    concept_id: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    # The comparison form the learner model deduplicates on. Stored so
    # the uniqueness the in-memory model enforced in Python is enforced
    # by the database too, rather than only by whoever remembers to.
    match_key: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    first_observed_attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    last_checked_attempt: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )

    __table_args__ = (
        UniqueConstraint(
            "progress_id", "match_key", name="uq_misconception_progress_key"
        ),
        CheckConstraint(
            "status in ('active','resolved')", name="ck_misconception_status"
        ),
    )

    progress: Mapped[ConceptProgressRow] = relationship(
        back_populates="misconceptions"
    )


class ExplanationStrategyRow(Base):
    """A teaching style already tried on this learner for this concept.

    Ordered by when it was used, so the Planner can be told what has
    been tried without also being told how each one went — that is the
    learning history's job, and mixing them would let a style's outcome
    leak into a list that is only supposed to say "already seen".
    """

    __tablename__ = "explanation_strategies"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("learners.user_id", ondelete="CASCADE"), nullable=False
    )
    progress_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("concept_progress.id", ondelete="CASCADE"), nullable=False
    )
    concept_id: Mapped[str] = mapped_column(String(128), nullable=False)
    strategy: Mapped[str] = mapped_column(Text, nullable=False)
    used_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "progress_id", "strategy", name="uq_strategy_progress_style"
        ),
    )

    progress: Mapped[ConceptProgressRow] = relationship(back_populates="strategies")


class LearningHistoryRow(Base):
    """One evaluated attempt, in the order it happened.

    Append-only. `mastery_after_attempt` is stored rather than
    recomputed so progression can be read straight out of the table
    without replaying the blend formula over every past score — and so
    that changing the formula later cannot silently rewrite history.
    """

    __tablename__ = "learning_history"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("learners.user_id", ondelete="CASCADE"), nullable=False
    )
    concept_id: Mapped[str] = mapped_column(String(128), nullable=False)
    concept: Mapped[str] = mapped_column(Text, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    mastery_after_attempt: Mapped[float] = mapped_column(Float, nullable=False)
    understanding: Mapped[str] = mapped_column(String(16), nullable=False)
    adaptation_action: Mapped[str] = mapped_column(String(32), nullable=False)
    explanation_style: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "understanding in ('struggling','partial','mastered')",
            name="ck_history_understanding",
        ),
        Index("ix_history_user_concept", "user_id", "concept_id"),
    )

    learner: Mapped[Learner] = relationship(back_populates="history")


class AssessmentRow(Base):
    """A generated question set, answer key included, kept server-side.

    The whole reason this is a table and not a response field: send the
    correct option ids to the browser and the answers are in the page.
    The learner gets `assessment_id` and nothing else, and the key is
    read back only by a request that proves it is the same authenticated
    user the assessment was issued to.
    """

    __tablename__ = "assessments"

    assessment_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    concept_id: Mapped[str] = mapped_column(String(128), nullable=False)
    # The full Assessment, answer key and all. JSONB rather than a
    # question table: nothing queries inside it, and the shape it has to
    # round-trip is a Pydantic contract that already validates itself.
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="issued"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "status in ('issued','answered')", name="ck_assessment_status"
        ),
        # Redundant on its own — assessment_id is already the primary key
        # — and there so a submission can point at the PAIR. That is what
        # makes "a sitting belongs to the learner the assessment was
        # issued to" a fact the database enforces rather than an ordering
        # the orchestrator happens to use.
        UniqueConstraint(
            "assessment_id", "user_id", name="uq_assessment_user"
        ),
        Index("ix_assessments_user", "user_id"),
    )


class AssessmentSubmissionRow(Base):
    """The record that makes a submission happen exactly once.

    `assessment_id` is the primary key, and that single fact is the
    idempotency mechanism. An assessment is one sitting; the handle it
    was issued under is that sitting's identity. Inserting this row in
    the same transaction as the learner update means the attempt and the
    claim that it happened either both land or neither does, and a
    second concurrent submission loses the insert and replays instead.

    Two payloads, written at different times and for different reasons:

      evidence  the marked review, the grade and the decision. Written in
                the committing transaction, because they are what the
                attempt actually produced.
      outcome   the full response including the follow-up lesson. Written
                afterwards, because building it needs Gemini and a render
                and must not hold a database transaction open.

    A row with evidence and no outcome is therefore not corrupt: it is a
    submission whose follow-up teaching never arrived. Replaying it
    returns the marked result with next_lesson.status = 'unavailable',
    which is exactly what that status means.
    """

    __tablename__ = "assessment_submissions"

    assessment_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    concept_id: Mapped[str] = mapped_column(String(128), nullable=False)
    answers: Mapped[dict] = mapped_column(JSONB, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    understanding: Mapped[str] = mapped_column(String(16), nullable=False)
    adaptation_action: Mapped[str] = mapped_column(String(32), nullable=False)
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False)
    outcome: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # The pair, not just the handle. A submission may only name an
        # assessment that was issued to the same user, so one learner
        # cannot take the submission row belonging to another learner's
        # sitting — which, since the handle is this table's primary key,
        # would have locked its real owner out of their own assessment
        # permanently.
        ForeignKeyConstraint(
            ["assessment_id", "user_id"],
            ["assessments.assessment_id", "assessments.user_id"],
            ondelete="CASCADE",
            name="fk_submission_assessment_user",
        ),
        Index("ix_submissions_user", "user_id"),
    )


class VideoJobRow(Base, TimestampMixin):
    """What became of one lesson's render, as far as the database knows.

    Metadata only. The MP4 itself stays a file, behind the storage
    abstraction that already owns where videos live — a video is build
    output, and putting megabytes of it in PostgreSQL would buy nothing
    and cost a great deal.

    `job_id` is a digest of the lesson, so two learners taught the same
    lesson share one id and one file. They do not share a row: the
    unique constraint is on the pair, so each learner's view of the job
    is their own and no one can poll a job they were never given.
    """

    __tablename__ = "video_jobs"

    id: Mapped[uuid.UUID] = _uuid_pk()
    job_id: Mapped[str] = mapped_column(String(128), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    video_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    has_audio: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("job_id", "user_id", name="uq_video_job_user"),
        CheckConstraint(
            "status in ('queued','rendering','ready','failed')",
            name="ck_video_job_status",
        ),
        Index("ix_video_jobs_user", "user_id"),
    )
