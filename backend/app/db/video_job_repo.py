"""What the database knows about a render, which is less than it looks.

Metadata only, and worth being precise about why. PostgreSQL now
remembers that a job existed, who it belonged to and how it ended. It
does not make the rendering itself survive anything: the encode runs in
this process's thread pool, and a restart kills it exactly as it always
did. Storing a row called 'rendering' does not keep a thread alive, and
pretending otherwise would be the most misleading thing this phase could
do.

So the row is reconciled on startup instead. A job left `queued` or
`rendering` by a process that is no longer running is marked `failed`,
which is both true and a transition the existing state machine already
allows. The learner is told their video did not arrive rather than
watching a status that will never change again.

Finished files are the exception and need no reconciling: an MP4 on disk
outlives the process that wrote it, and the job runner already prefers a
file that exists to whatever it remembers.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import select, update

from app.db.models import VideoJobRow
from app.db.session import current_session, is_configured, session_scope
from app.models.video import VIDEO_FAILED_MESSAGE, LessonVideo

logger = logging.getLogger(__name__)

# What a job left behind by a dead process is told it became.
INTERRUPTED_MESSAGE = (
    "The video for this lesson was interrupted and could not be finished. "
    "Everything else in the lesson is ready to use."
)


def _user_id(learner_id: str) -> uuid.UUID:
    from app.db.learner_repo import as_user_id

    return as_user_id(learner_id)


def record(learner_id: str, video: LessonVideo) -> None:
    """Mirror a job's current state for this learner.

    Best-effort by design. A render that finished is a fact about a file
    on disk, and failing to write a row about it must not turn a
    perfectly good video into an error — so this never raises into the
    job runner.
    """
    if not is_configured():
        return
    try:
        with session_scope():
            _upsert(learner_id, video)
    except Exception:  # noqa: BLE001 - metadata must not break a render
        logger.exception("could not record video job %s", video.job_id)


def _upsert(learner_id: str, video: LessonVideo) -> None:
    session = current_session()
    user_id = _user_id(learner_id)

    row = session.scalar(
        select(VideoJobRow).where(
            VideoJobRow.job_id == video.job_id,
            VideoJobRow.user_id == user_id,
        )
    )
    if row is None:
        row = VideoJobRow(job_id=video.job_id, user_id=user_id, status=video.status)
        session.add(row)

    row.status = video.status
    row.video_url = video.video_url
    row.duration_seconds = video.duration_seconds
    row.has_audio = video.has_audio
    row.error = video.error
    session.flush()


def owns(learner_id: str, job_id: str) -> bool:
    """Whether this job was issued to this learner.

    The check that stops one learner polling another's job. A job id is
    a content digest and two learners taught the same lesson share it —
    but they do not share a row, so ownership is a fact the database can
    answer rather than something inferred from the id.

    Answers False when there is no database, rather than True. An
    ownership check that fails open is the wrong kind of convenient:
    without persistence the only authority on who asked is the job
    runner's own record, and the caller consults that first.
    """
    if not is_configured():
        return False
    try:
        with session_scope():
            return (
                current_session().scalar(
                    select(VideoJobRow.id).where(
                        VideoJobRow.job_id == job_id,
                        VideoJobRow.user_id == _user_id(learner_id),
                    )
                )
                is not None
            )
    except Exception:  # noqa: BLE001
        logger.exception("could not check ownership of video job %s", job_id)
        return False


def find(learner_id: str, job_id: str) -> LessonVideo | None:
    """This learner's view of a job, rebuilt from its row."""
    if not is_configured():
        return None
    with session_scope():
        row = current_session().scalar(
            select(VideoJobRow).where(
                VideoJobRow.job_id == job_id,
                VideoJobRow.user_id == _user_id(learner_id),
            )
        )
        if row is None:
            return None
        return LessonVideo(
            job_id=row.job_id,
            status=row.status,
            video_url=row.video_url,
            duration_seconds=row.duration_seconds,
            has_audio=row.has_audio,
            error=row.error or (VIDEO_FAILED_MESSAGE if row.status == "failed" else None),
        )


def reconcile_interrupted() -> int:
    """Settle jobs whose process is gone. Returns how many were settled.

    Run once at startup. Anything still `queued` or `rendering` was
    being worked on by a process that no longer exists, so it is marked
    failed — a legal transition, and the honest one.
    """
    if not is_configured():
        return 0
    try:
        with session_scope():
            result = current_session().execute(
                update(VideoJobRow)
                .where(VideoJobRow.status.in_(("queued", "rendering")))
                .values(status="failed", error=INTERRUPTED_MESSAGE)
            )
            settled = result.rowcount or 0
    except Exception:  # noqa: BLE001 - never stop the app from starting
        logger.exception("could not reconcile interrupted video jobs")
        return 0

    if settled:
        logger.info("settled %d video job(s) interrupted by a restart", settled)
    return settled
