"""What the API says about a lesson's video.

Kept apart from learning.py on purpose. Those models are the contract
between agents — what is taught and what it means. These describe an
artifact produced from one of them, and the distinction matters: a
VisualLesson must stay free of file paths, durations and encoding
settings, so anything of that sort lives here instead.

Nothing here is semantic. A learner's lesson is unchanged whether its
video rendered, failed or is still being made.
"""

from typing import Literal

from pydantic import BaseModel, Field

VideoStatus = Literal["queued", "rendering", "ready", "failed"]


class LessonVideo(BaseModel):
    """The video for one lesson, whatever state it is in.

    One shape for every state so the frontend has one thing to render
    and one field to branch on. `video_url` is a path the browser can
    fetch, never a filesystem path — where the file actually lives is
    the storage layer's business and no client's.
    """

    job_id: str = Field(
        description=(
            "Handle for this rendering job. Poll /video-jobs/{job_id} "
            "while the status is queued or rendering."
        )
    )
    status: VideoStatus = Field(
        description=(
            "queued = accepted, not started; rendering = in progress; "
            "ready = video_url is playable; failed = it will not arrive"
        )
    )
    video_url: str | None = Field(
        default=None,
        description="Browser-fetchable URL, set only once status is 'ready'",
    )
    duration_seconds: float | None = Field(
        default=None, description="Length of the finished video"
    )
    has_audio: bool = Field(
        default=False,
        description=(
            "Whether narration was successfully synthesized and muxed in. "
            "False means the video is silent, which is a degraded but "
            "perfectly usable lesson."
        ),
    )
    error: str | None = Field(
        default=None,
        description=(
            "A short, learner-safe reason the video could not be made. "
            "Never a traceback, a path, or a provider message."
        ),
    )

    def is_settled(self) -> bool:
        """True once there is nothing left to wait for."""
        return self.status in ("ready", "failed")


# What a learner is told when rendering fails. Deliberately one fixed
# sentence: the real reason is logged server-side, and a learner can do
# nothing with "ffmpeg exited 1" except lose confidence.
VIDEO_FAILED_MESSAGE = (
    "The video for this lesson could not be prepared. Everything else in "
    "the lesson is ready to use."
)
