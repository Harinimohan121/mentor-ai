"""What happened, in order, with enough detail to follow one learner through.

Structured logging and nothing more. No platform, no exporter, no
sampling — a named event, a correlation id and a few fields, written
through the standard library's logger so whatever runs the process
decides where it goes.

Two rules the rest of the code depends on:

  Nothing sensitive is recorded. No API key, no prompt, no model
  response, no learner answer, no file path. The fields are the ones
  needed to follow a workflow, and a learner id is an opaque handle the
  project already treats as non-secret.

  Nothing here reaches the renderer's output. Timings and correlation
  ids are observed alongside a render, never passed into it: the video
  a lesson produces must not depend on when it was made or what it was
  called, or determinism is gone.
"""

from __future__ import annotations

import logging
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

logger = logging.getLogger("mentor.events")

# The events worth being able to grep for. A closed set, so a typo is a
# NameError rather than an event nobody ever finds.
LEARNING_REQUEST_STARTED = "LEARNING_REQUEST_STARTED"
CONCEPT_ANALYZED = "CONCEPT_ANALYZED"
LESSON_GENERATED = "LESSON_GENERATED"
LEARNING_REQUEST_COMPLETED = "LEARNING_REQUEST_COMPLETED"
VIDEO_JOB_CREATED = "VIDEO_JOB_CREATED"
VIDEO_JOB_REUSED = "VIDEO_JOB_REUSED"
VIDEO_JOB_RENDERING = "VIDEO_JOB_RENDERING"
VIDEO_JOB_READY = "VIDEO_JOB_READY"
VIDEO_JOB_FAILED = "VIDEO_JOB_FAILED"
ASSESSMENT_SUBMITTED = "ASSESSMENT_SUBMITTED"
ASSESSMENT_REPLAYED = "ASSESSMENT_REPLAYED"
LEARNER_UPDATED = "LEARNER_UPDATED"
ADAPTATION_DECIDED = "ADAPTATION_DECIDED"
NEXT_LESSON_GENERATED = "NEXT_LESSON_GENERATED"
NEXT_LESSON_UNAVAILABLE = "NEXT_LESSON_UNAVAILABLE"
LLM_UNAVAILABLE = "LLM_UNAVAILABLE"

# Field names that must never be logged, whatever a caller passes. A
# blunt instrument on purpose: it is easier to keep a deny-list honest
# than to audit every call site.
_NEVER_LOG = frozenset({
    "api_key", "gemini_api_key", "tts_api_key", "key", "token", "secret",
    "password", "prompt", "response", "narration", "answers", "answer",
    "path", "file_path", "output_path", "video_path",
})

_correlation: ContextVar[str | None] = ContextVar("correlation_id", default=None)


def configure_logging(level: int = logging.INFO) -> None:
    """Make sure events actually appear when the app runs.

    Without this they are emitted and dropped. Uvicorn installs its own
    handlers and leaves the root logger alone, so a library logger with
    no handler of its own writes into nothing — the events would exist
    in tests, which attach a handler, and nowhere else.

    One stream handler on the 'mentor' logger, and propagation off so
    the lines are not printed twice by anything above it. Idempotent, so
    a reload does not stack handlers.
    """
    root = logging.getLogger("mentor")
    root.setLevel(level)
    root.propagate = False

    if any(getattr(h, "_mentor", False) for h in root.handlers):
        return

    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s:     %(message)s"))
    handler._mentor = True  # type: ignore[attr-defined]
    root.addHandler(handler)


def new_correlation_id() -> str:
    """A fresh handle for one workflow.

    Random, and deliberately never given to the renderer: it identifies a
    request, not a lesson, and two identical lessons must still produce
    identical bytes.
    """
    return uuid.uuid4().hex[:12]


def current_correlation_id() -> str | None:
    return _correlation.get()


@contextmanager
def correlate(correlation_id: str | None = None):
    """Tag everything logged inside this block with one id.

    A ContextVar rather than a parameter threaded through twelve
    functions, and it follows the request rather than the thread — a
    background render started inside the block inherits it.
    """
    token = _correlation.set(correlation_id or new_correlation_id())
    try:
        yield _correlation.get()
    finally:
        _correlation.reset(token)


def event(name: str, **fields) -> None:
    """Record one workflow event.

    Anything whose name is on the deny-list is dropped rather than
    redacted, because a field that should not be logged should not be
    half-logged either.
    """
    safe = {
        key: value for key, value in fields.items()
        if key.lower() not in _NEVER_LOG
    }
    correlation = _correlation.get()
    if correlation:
        safe = {"correlation_id": correlation, **safe}

    logger.info(
        "%s %s", name,
        " ".join(f"{key}={value!r}" for key, value in safe.items()),
        extra={"event": name, "fields": safe},
    )


# --------------------------------------------------------------------------
# timing
# --------------------------------------------------------------------------

@dataclass
class Timings:
    """How long each stage took, in seconds.

    Measured beside the work, never inside the artifact. Nothing here is
    a quality score and nothing here is written into a frame.
    """

    stages: dict[str, float] = field(default_factory=dict)

    @contextmanager
    def measure(self, stage: str):
        started = time.perf_counter()
        try:
            yield
        finally:
            self.stages[stage] = round(time.perf_counter() - started, 3)

    @property
    def total_seconds(self) -> float:
        return round(sum(self.stages.values()), 3)

    def as_fields(self) -> dict[str, float]:
        return {f"{stage}_seconds": value for stage, value in self.stages.items()}
