"""Turning one VisualLesson into one stored, playable video.

The seam between teaching and artifacts. Above it, the orchestrator
knows a lesson has a video and nothing about how; below it, the renderer
knows how to draw and nothing about lessons having learners. This module
is the only place that knows both, and all it does is sequence them:

    render to a temporary file  ->  publish into storage  ->  a URL

Failure is contained here too. A lesson whose video will not render is
still a lesson: the caller gets a LessonVideo marked failed with a
sentence a learner can read, the real reason goes to the log, and the
concept explanation, plan and assessment are untouched.
"""

import logging
import tempfile
from pathlib import Path

from app.models.learning import VisualLesson
from app.models.video import VIDEO_FAILED_MESSAGE, LessonVideo
from app.services import video_composer, video_storage
from app.services.video_layout import VideoRenderConfig, total_duration
from app.services.video_renderer import render_visual_lesson

logger = logging.getLogger(__name__)


def build_lesson_video(
    lesson: VisualLesson,
    config: VideoRenderConfig | None = None,
) -> LessonVideo:
    """Render a lesson and store the result, or report why it could not be.

    Never raises. Every caller of this is in the middle of assembling a
    learning session, and a video is the one part of that session the
    learner can do without — so a failure here becomes a value, not an
    exception that takes the lesson down with it.

    Rendering goes to a temporary file and the finished video is moved
    into storage, so nothing incomplete is ever reachable by URL.
    """
    config = config or VideoRenderConfig()
    video_id = video_storage.video_id_for(lesson)
    store = video_storage.storage

    # The id is the lesson's content digest, so an identical lesson has
    # already been rendered and there is nothing to do. This is what
    # keeps a re-asked question from re-encoding the same video.
    if store.exists(video_id):
        logger.info("reusing stored video %s", video_id)
        return LessonVideo(
            job_id=video_id,
            status="ready",
            video_url=store.url_for(video_id),
            duration_seconds=round(total_duration(lesson, config), 2),
        )

    scratch = Path(tempfile.mkdtemp(prefix="mentor-render-"))
    silent = scratch / "silent.mp4"

    try:
        # Speech first, because it decides the timing. A scene holds for
        # as long as its narration actually takes to say, so the audio
        # has to exist before the frames are laid out against it.
        narration = video_composer.narrate(lesson, scratch / "speech")
        durations = narration.scene_durations()

        render_visual_lesson(
            lesson, silent, config=config, narration_seconds=durations
        )

        finished, has_audio = _add_narration(
            lesson, narration, config, silent, scratch
        )

        url = store.publish(finished, video_id)
        return LessonVideo(
            job_id=video_id,
            status="ready",
            video_url=url,
            duration_seconds=round(
                total_duration(lesson, config, durations), 2
            ),
            has_audio=has_audio,
        )
    except Exception:
        # Logged in full server-side; the learner gets one sentence.
        logger.exception("video rendering failed for %s", video_id)
        return LessonVideo(
            job_id=video_id, status="failed", error=VIDEO_FAILED_MESSAGE
        )
    finally:
        _discard(scratch)


def _add_narration(
    lesson: VisualLesson,
    narration,
    config: VideoRenderConfig,
    silent: Path,
    scratch: Path,
) -> tuple[Path, bool]:
    """Mux the narration on, or keep the silent cut.

    Two ways this ends with a silent video, and both are fine: nothing
    actually spoke — the configured voice is the silent stand-in — so
    there is no point muxing an empty track; or muxing failed, in which
    case the picture is already rendered and a silent lesson is far
    better than no lesson. Only the second is worth a log line.
    """
    if not narration.is_speech:
        return silent, False

    try:
        track = video_composer.build_track(
            lesson, narration, config, scratch / "narration.wav"
        )
        narrated = scratch / "narrated.mp4"
        video_composer.mux(silent, track, narrated)
        return narrated, video_composer.has_audio_stream(narrated)
    except Exception:
        logger.exception("narration could not be attached; keeping it silent")
        return silent, False


def request_lesson_video(
    lesson: VisualLesson, learner_id: str | None = None
) -> LessonVideo:
    """Ask for this lesson's video. What the orchestrator calls.

    Named for the request rather than the work, which is what let this
    become asynchronous without the orchestrator noticing. It returns at
    once with a queued job; the browser polls /video-jobs/{job_id} and
    the learner reads the explanation in the meantime.

    `learner_id` says who this job belongs to, so the job's state can be
    recorded against them and nobody else can poll it. It is optional
    because a job id is a digest of the lesson and the render itself is
    learner-independent: rendering works perfectly well with nobody
    attached, which is how the tests exercise it.

    Imported here rather than at module scope because the job runner
    calls back into build_lesson_video above, and a top-level import
    would be circular.
    """
    from app.services.video_jobs import jobs

    return jobs.submit(lesson, learner_id=learner_id)


def _discard(directory: Path) -> None:
    """Remove the scratch directory, including any partial output."""
    import shutil

    shutil.rmtree(directory, ignore_errors=True)
