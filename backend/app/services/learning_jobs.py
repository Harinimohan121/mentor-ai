"""Preparing a lesson without holding the request open.

A lesson is five model calls in sequence. On a good day that is twenty
to forty seconds, and on a bad one well over a minute — all of it spent,
until now, inside one HTTP request that returned nothing until the very
end. The learner saw a spinner and a clock and had no way to tell a slow
lesson from a stuck one.

This is the same shape as video_jobs, deliberately: an in-process
dictionary, a lock and a thread pool, no broker. POST /learn/jobs puts a
job here and answers at once with its handle; the browser polls
GET /learn/jobs/{id}, and each poll says which stage the pipeline has
actually reached. The stages are reported by the orchestrator at the
moment each one begins, so nothing on screen is a guess.

What this does NOT change is how long a lesson takes. Gemini is exactly
as fast as it was. What changes is that the learner has an answer in
milliseconds, and a truthful one every poll after that.

Rules the implementation is built around:

  A job belongs to the learner who asked for it. Its id is a random
  handle, and a job asked about by anybody else is reported as not
  existing — the same answer as an id that never did.

  One lesson in preparation per learner. Asking for another supersedes
  the first, which stops at its next stage boundary instead of spending
  quota on a lesson nobody will see. Asking for the SAME thing again
  while it is still being prepared returns the job already running, so
  a double click cannot start a second pipeline.

  Cancelling is cooperative. A model call already in flight cannot be
  recalled, so a cancelled job finishes that call and stops before the
  next. Stopped before its final stage, it stores no assessment and
  requests no video: nothing is left half-recorded.

  A job is only 'ready' when the whole session is. There is no partial
  lesson: the learner either gets everything /learn would have returned
  or a failure saying why.

  Jobs live in memory. A restart loses the ones in progress, and a poll
  for one then answers 404 — which the frontend reports as a lesson that
  was interrupted, and offers to start again.
"""

from __future__ import annotations

import contextvars
import logging
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Literal

from pydantic import BaseModel

from app.models.learning import LearningSession

logger = logging.getLogger(__name__)

JobStatus = Literal["queued", "working", "ready", "failed", "cancelled"]

# Several at once, unlike rendering: a lesson is almost entirely waiting
# on the network, so a second learner's lesson should not queue behind
# the first one's model calls.
_MAX_WORKERS = 4

# How long a finished job is kept for its owner to collect. Long enough
# for a tab that was in the background to come back and pick it up.
_RETAIN_SECONDS = 30 * 60


class LearningCancelled(Exception):
    """Raised at a stage boundary when the job's learner has moved on."""


class JobFailure(BaseModel):
    """Mentor's failure contract, the same one /learn answers with."""

    code: str
    message: str
    retryable: bool


class LearningJobView(BaseModel):
    """What a poll says. The session is present only once it is ready."""

    job_id: str
    status: JobStatus
    # The stage in progress while working; None before the first stage
    # begins and once the job has settled.
    stage: str | None = None
    # Stages the pipeline has moved past. Only ever what the orchestrator
    # reported — a stage is listed here because the next one began.
    stages_completed: list[str] = []
    elapsed_seconds: float = 0.0
    session: LearningSession | None = None
    failure: JobFailure | None = None


@dataclass
class _Job:
    job_id: str
    owner: str
    prompt: str
    created: float
    status: JobStatus = "queued"
    stage: str | None = None
    completed: list[str] = field(default_factory=list)
    finished: float | None = None
    session: LearningSession | None = None
    failure: JobFailure | None = None
    cancel_requested: bool = False

    @property
    def settled(self) -> bool:
        return self.status in ("ready", "failed", "cancelled")


# What building a lesson looks like to this module: a learner, a prompt
# and a stage callback in, a session out. The orchestrator's function in
# production; a stub in tests.
Builder = Callable[[str, str, Callable[[str], None]], LearningSession]

# Turns an exception into the failure contract, logging it as it goes.
# Supplied by the API layer, which owns that contract.
Describer = Callable[[Exception], JobFailure]


class LearningJobs:
    """Every lesson this process is preparing, and the pool preparing them."""

    def __init__(self, max_workers: int = _MAX_WORKERS, clock=time.monotonic) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, _Job] = {}
        self._futures: dict[str, Future] = {}
        self._clock = clock
        self._pool = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="mentor-learn"
        )

    # -- asking ---------------------------------------------------------

    def submit(
        self, owner: str, prompt: str, build: Builder, describe: Describer
    ) -> LearningJobView:
        """Start preparing a lesson, or return the one already being prepared.

        Returns immediately. The work runs on the pool, in a copy of the
        caller's context so the request's correlation id follows it into
        the log.
        """
        now = self._clock()
        with self._lock:
            self._prune(now)

            for job in self._jobs.values():
                if job.owner != owner or job.settled or job.cancel_requested:
                    continue
                if job.prompt == prompt:
                    # The same question, still being answered. A double
                    # click or a resend, not a new request.
                    return self._view(job, now)
                # A different question supersedes it: latest wins, as it
                # does in the browser, and the old one stops spending.
                job.cancel_requested = True

            job = _Job(
                job_id=uuid.uuid4().hex, owner=owner, prompt=prompt, created=now
            )
            self._jobs[job.job_id] = job
            view = self._view(job, now)

        context = contextvars.copy_context()
        future = self._pool.submit(
            context.run, self._run, job.job_id, build, describe
        )
        with self._lock:
            self._futures[job.job_id] = future
        return view

    def get(self, owner: str, job_id: str) -> LearningJobView | None:
        """This learner's job, or None — for a stranger's job as well."""
        now = self._clock()
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.owner != owner:
                return None
            return self._view(job, now)

    def cancel(self, owner: str, job_id: str) -> LearningJobView | None:
        """Ask a job to stop at its next stage boundary. Idempotent."""
        now = self._clock()
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.owner != owner:
                return None
            if not job.settled:
                job.cancel_requested = True
                if job.status == "queued":
                    # Never started: nothing to wait for.
                    self._settle(job, "cancelled", now)
            return self._view(job, now)

    # -- doing ----------------------------------------------------------

    def _run(self, job_id: str, build: Builder, describe: Describer) -> None:
        """Prepare one lesson. Never raises: every outcome is a status."""
        with self._lock:
            job = self._jobs[job_id]
            if job.settled:
                return
            if job.cancel_requested:
                self._settle(job, "cancelled", self._clock())
                return
            job.status = "working"
            owner, prompt = job.owner, job.prompt

        def on_stage(name: str) -> None:
            with self._lock:
                if job.cancel_requested:
                    raise LearningCancelled(name)
                if job.stage is not None:
                    job.completed.append(job.stage)
                job.stage = name

        try:
            session = build(owner, prompt, on_stage)
        except LearningCancelled:
            with self._lock:
                self._settle(job, "cancelled", self._clock())
            return
        except Exception as exc:  # noqa: BLE001 - a failure is a status
            failure = describe(exc)
            with self._lock:
                job.failure = failure
                self._settle(job, "failed", self._clock())
            return

        with self._lock:
            if job.stage is not None:
                job.completed.append(job.stage)
            job.session = session
            self._settle(job, "ready", self._clock())

    # -- bookkeeping ------------------------------------------------------

    @staticmethod
    def _settle(job: _Job, status: JobStatus, now: float) -> None:
        job.status = status
        job.stage = None
        job.finished = now

    def _prune(self, now: float) -> None:
        """Forget finished jobs nobody collected. Called under the lock."""
        stale = [
            job_id for job_id, job in self._jobs.items()
            if job.finished is not None and now - job.finished > _RETAIN_SECONDS
        ]
        for job_id in stale:
            self._jobs.pop(job_id, None)
            self._futures.pop(job_id, None)

    @staticmethod
    def _view(job: _Job, now: float) -> LearningJobView:
        end = job.finished if job.finished is not None else now
        return LearningJobView(
            job_id=job.job_id,
            status=job.status,
            stage=job.stage,
            stages_completed=list(job.completed),
            elapsed_seconds=round(max(0.0, end - job.created), 1),
            session=job.session if job.status == "ready" else None,
            failure=job.failure if job.status == "failed" else None,
        )

    # -- testing ---------------------------------------------------------

    def wait(self, job_id: str, timeout: float = 30.0) -> None:
        """Block until a job's worker has returned. Tests only."""
        with self._lock:
            future = self._futures.get(job_id)
        if future is not None:
            future.result(timeout=timeout)

    def reset(self) -> None:
        with self._lock:
            self._jobs.clear()
            self._futures.clear()


jobs: LearningJobs = LearningJobs()


def use_jobs(replacement: LearningJobs) -> LearningJobs:
    """Install a different job runner. Returns the previous one."""
    global jobs
    previous, jobs = jobs, replacement
    return previous
