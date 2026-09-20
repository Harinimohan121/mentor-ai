"""Rendering a lesson without holding the request open.

A lesson is written in a few seconds; its video takes longer, and a
learner should not wait for the second to start reading the first. So
/learn now returns as soon as the teaching is ready, with a handle the
browser can poll.

Deliberately small. One dictionary, one lock and a thread pool — no
broker, no worker process, no database. What matters at this stage is
the boundary, not the machinery behind it: everything above talks to
`submit` and `get`, so replacing the pool with a real queue later is a
change to this file alone.

Two properties the implementation is built around:

  A job is identified by what it renders, not by when it was asked for.
  The id is the lesson's content digest, so asking twice is the same
  job — and polling, retrying or reloading cannot start a second render
  of identical work.

  A job is only READY when the file is. Rendering writes to a temporary
  path and publishes on success, so there is no window in which a URL
  points at a file still being written.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor

from app.models.learning import VisualLesson
from app.models.video import VIDEO_FAILED_MESSAGE, LessonVideo
from app.services import lesson_video, observability, video_storage
from app.services.observability import Timings, event

logger = logging.getLogger(__name__)

# One at a time. Encoding is CPU-bound and a second concurrent render
# would slow the first without finishing sooner; a queue of one keeps
# the machine responsive and the ordering obvious.
_MAX_WORKERS = 1


class IllegalJobTransition(RuntimeError):
    """A job was asked to move to a state it cannot reach from here."""


# The lifecycle, written down rather than implied by control flow.
#
#   queued    -> rendering    work started
#   queued    -> failed       it died before it began
#   rendering -> ready        the file exists and is complete
#   rendering -> failed       it did not
#   failed    -> queued       a deliberate retry: a new submission of a
#                             lesson whose last attempt failed is allowed
#                             to try again
#
# Everything else is refused. In particular nothing leaves 'ready': a
# finished video does not un-finish, and a second job must not be able to
# walk a published URL backwards into 'rendering'.
_ALLOWED: dict[str, frozenset[str]] = {
    "queued": frozenset({"rendering", "failed"}),
    "rendering": frozenset({"ready", "failed"}),
    "ready": frozenset(),
    "failed": frozenset({"queued"}),
}


def can_transition(current: str | None, target: str) -> bool:
    """Whether a job may move from `current` to `target`.

    `None` means the job does not exist yet, and a job may only come
    into being queued or — when its file is already on disk — ready.
    """
    if current is None:
        return target in ("queued", "ready")
    return target in _ALLOWED.get(current, frozenset())


class VideoJobs:
    """Every render this process knows about, and the pool running them."""

    def __init__(self, max_workers: int = _MAX_WORKERS) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, LessonVideo] = {}
        self._futures: dict[str, Future] = {}
        self._pool = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="mentor-render"
        )

    # -- asking ---------------------------------------------------------

    def submit(self, lesson: VisualLesson) -> LessonVideo:
        """Ask for this lesson's video, and get its current state back.

        Returns immediately. The three outcomes, in the order they are
        checked, are also the three ways a duplicate is avoided: the file
        already exists, a job for it is already running, or there is
        genuinely new work to do.
        """
        job_id = video_storage.video_id_for(lesson)
        store = video_storage.storage

        with self._lock:
            # Already rendered in an earlier run or an earlier session.
            existing = self._jobs.get(job_id)

            # Already rendered, here or in an earlier run. A finished
            # file outranks whatever this process happens to remember.
            if store.exists(job_id):
                ready = LessonVideo(
                    job_id=job_id,
                    status="ready",
                    video_url=store.url_for(job_id),
                )
                if existing is None or existing.status != "ready":
                    self._jobs[job_id] = ready
                return self._jobs[job_id]

            # Already asked for. Polling must not enqueue a second render
            # of the same lesson, and neither must a reload. A job whose
            # last attempt failed is allowed to try again.
            if existing is not None and existing.status != "failed":
                return existing

            queued = LessonVideo(job_id=job_id, status="queued")
            self._jobs[job_id] = queued
            self._futures[job_id] = self._pool.submit(self._render, job_id, lesson)
            return queued

    def get(self, job_id: str) -> LessonVideo | None:
        """The current state of a job, or None if there is no such job."""
        with self._lock:
            return self._jobs.get(job_id)

    # -- doing ----------------------------------------------------------

    def _render(self, job_id: str, lesson: VisualLesson) -> None:
        """Run one render. Never raises: a failure is a status."""
        self._set(job_id, LessonVideo(job_id=job_id, status="rendering"))
        event(observability.VIDEO_JOB_RENDERING, job_id=job_id)
        timings = Timings()

        try:
            with timings.measure("render"):
                finished = lesson_video.build_lesson_video(lesson)
        except Exception:  # noqa: BLE001 - belt and braces; build_ catches too
            logger.exception("render job %s crashed", job_id)
            finished = LessonVideo(
                job_id=job_id, status="failed", error=VIDEO_FAILED_MESSAGE
            )

        self._set(job_id, finished)
        event(
            observability.VIDEO_JOB_READY if finished.status == "ready"
            else observability.VIDEO_JOB_FAILED,
            job_id=job_id, has_audio=finished.has_audio,
            video_seconds=finished.duration_seconds,
            **timings.as_fields(),
        )

    def _set(self, job_id: str, value: LessonVideo) -> None:
        """Move a job to a new state, refusing any move that is not legal.

        Checked rather than assumed. Two threads, a retry and a
        already-on-disk shortcut all write here, and a silent illegal
        write is exactly the kind of thing that turns into a URL pointing
        at nothing.
        """
        with self._lock:
            current = self._jobs.get(job_id)
            if not can_transition(
                current.status if current else None, value.status
            ):
                raise IllegalJobTransition(
                    f"job {job_id} cannot move from "
                    f"{current.status if current else 'nothing'!r} to "
                    f"{value.status!r}"
                )
            if value.status == "ready" and not value.video_url:
                raise IllegalJobTransition(
                    f"job {job_id} cannot be ready without a video_url"
                )
            self._jobs[job_id] = value

    # -- testing ---------------------------------------------------------

    def wait(self, job_id: str, timeout: float = 120.0) -> LessonVideo | None:
        """Block until a job settles. For tests and manual checks only.

        Nothing in a request path calls this — the whole point of the
        job is that the request does not wait.
        """
        with self._lock:
            future = self._futures.get(job_id)
        if future is not None:
            future.exception(timeout=timeout)
        return self.get(job_id)

    def reset(self) -> None:
        """Forget every job. Used by tests to isolate cases."""
        with self._lock:
            self._jobs.clear()
            self._futures.clear()


class InlineVideoJobs(VideoJobs):
    """Renders in the calling thread, so a test is deterministic.

    Same public behaviour, including deduplication; only the timing
    differs. A test that needs to see a queued job uses the real one.
    """

    def __init__(self) -> None:
        super().__init__(max_workers=1)

    def submit(self, lesson: VisualLesson) -> LessonVideo:
        job_id = video_storage.video_id_for(lesson)
        store = video_storage.storage

        with self._lock:
            existing = self._jobs.get(job_id)
            if store.exists(job_id):
                ready = LessonVideo(
                    job_id=job_id, status="ready",
                    video_url=store.url_for(job_id),
                )
                if existing is None or existing.status != "ready":
                    self._jobs[job_id] = ready
                return self._jobs[job_id]
            if existing is not None and existing.status != "failed":
                return existing

            # Queue it inside the lock, exactly as the pooled runner
            # does. Rendering enters from 'queued', so skipping this
            # would make the very first transition an illegal one.
            self._jobs[job_id] = LessonVideo(job_id=job_id, status="queued")

        self._render(job_id, lesson)
        return self.get(job_id)  # type: ignore[return-value]


jobs: VideoJobs = VideoJobs()


def use_jobs(replacement: VideoJobs) -> VideoJobs:
    """Install a different job runner. Returns the previous one."""
    global jobs
    previous, jobs = jobs, replacement
    return previous
