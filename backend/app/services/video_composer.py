"""Narrating a lesson: speech per scene, then one track muxed onto video.

Two jobs, in order.

First, timing. Phase 2 sized each scene from its narration's character
count, which was explicitly a placeholder. Now the narration is actually
spoken, so a scene is as long as the sentence it takes to say — measured,
not estimated. That is the whole reason to synthesize before rendering
rather than after.

Second, alignment. The visual timeline is a fade into each scene and
then a hold; the narration belongs in the hold, because a line that
starts while the previous scene is still dissolving is a line nobody
hears the beginning of. So the audio track is built as:

    silence(fade)  speech(scene 1)  silence(rest of hold)  silence(fade) …

which is the same length as the video by construction, not by luck.

Concatenation is done with the `wave` module and padding is literal
zeroes, so no dependency is needed for either. ffmpeg is used once, to
mux the finished track onto the finished video.
"""

from __future__ import annotations

import logging
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path

from app.models.learning import VisualLesson
from app.services import tts
from app.services.tts import (
    CHANNELS,
    SAMPLE_RATE,
    SAMPLE_WIDTH,
    SpeechClip,
    TextToSpeechService,
)
from app.services.video_layout import VideoRenderConfig

logger = logging.getLogger(__name__)


class CompositionError(RuntimeError):
    """Audio could not be attached to the video."""


@dataclass(frozen=True)
class Narration:
    """A lesson's speech: one clip per scene, and the track they became.

    `outcome` distinguishes three situations that all end in a playable
    video but mean different things to whoever is looking at the logs:

      spoken       every scene, or some of them, actually has a voice
      unavailable  no voice is configured — the expected state of a
                   default install, and not a fault
      failed       a voice was configured and did not work

    Only `is_speech` reaches the API, as `has_audio`. The distinction
    stays internal because a learner cannot act on it and a provider's
    reason is not theirs to see.
    """

    clips: dict[str, SpeechClip]
    track: Path | None
    is_speech: bool
    outcome: str = "unavailable"

    def scene_durations(self) -> dict[str, float]:
        """How long each scene must hold to fit its narration."""
        return {
            scene_id: clip.duration_seconds
            for scene_id, clip in self.clips.items()
        }


def narrate(
    lesson: VisualLesson,
    workspace: Path,
    service: TextToSpeechService | None = None,
) -> Narration:
    """Synthesize every scene's narration.

    Raises nothing the caller has to handle for a partial failure: one
    scene that will not speak becomes silence of a plausible length, so
    the rest of the lesson keeps its voice and its timing.
    """
    service = service or tts.speech
    workspace.mkdir(parents=True, exist_ok=True)

    clips: dict[str, SpeechClip] = {}
    spoke = False
    threw = False

    for index, scene in enumerate(lesson.scenes):
        destination = workspace / f"scene-{index:03d}.wav"
        try:
            clip = service.synthesize(scene.narration, destination)
        except Exception:  # noqa: BLE001 - one scene must not sink the rest
            threw = True
            logger.exception(
                "narration failed for scene %s; using silence", scene.scene_id
            )
            seconds = tts.standin_duration(scene.narration)
            tts.write_silence(destination, seconds)
            clip = SpeechClip(destination, seconds, is_speech=False)

        clips[scene.scene_id] = clip
        spoke = spoke or clip.is_speech

    if spoke:
        outcome = "spoken"
    elif threw:
        outcome = "failed"
    else:
        outcome = "unavailable"

    logger.info(
        "narration for %r: %s (%d/%d scenes spoken)",
        lesson.title, outcome,
        sum(1 for c in clips.values() if c.is_speech), len(clips),
    )
    return Narration(clips=clips, track=None, is_speech=spoke, outcome=outcome)


def build_track(
    lesson: VisualLesson,
    narration: Narration,
    config: VideoRenderConfig,
    destination: Path,
) -> Path:
    """Lay the clips onto one track matching the video's own timeline.

    Uses build_timeline with the measured durations, so the arithmetic
    here and the arithmetic the renderer used are the same arithmetic —
    there is no second notion of how long a scene is.
    """
    from app.services.video_layout import build_timeline

    timeline = build_timeline(lesson, config, narration.scene_durations())

    with wave.open(str(destination), "wb") as out:
        out.setnchannels(CHANNELS)
        out.setsampwidth(SAMPLE_WIDTH)
        out.setframerate(SAMPLE_RATE)

        for timing in timeline:
            # Nothing is spoken over the fade into a scene.
            _write_silence_frames(out, timing.fade_in_seconds)

            clip = narration.clips.get(timing.scene_id)
            spoken = 0.0
            if clip is not None:
                spoken = _append(out, clip.path)

            # Then hold in silence for whatever is left of the scene.
            _write_silence_frames(out, max(0.0, timing.hold_seconds - spoken))

    return destination


def _write_silence_frames(out: wave.Wave_write, seconds: float) -> None:
    frames = max(0, int(round(seconds * SAMPLE_RATE)))
    if frames:
        out.writeframes(b"\x00" * (frames * SAMPLE_WIDTH * CHANNELS))


def _append(out: wave.Wave_write, source: Path) -> float:
    """Copy one clip in, resampling nothing. Returns its length.

    A clip whose format does not match is skipped rather than written
    as noise: a speech engine that ignored the requested format would
    otherwise produce a burst of static at full volume.
    """
    with wave.open(str(source), "rb") as clip:
        if (
            clip.getnchannels() != CHANNELS
            or clip.getsampwidth() != SAMPLE_WIDTH
            or clip.getframerate() != SAMPLE_RATE
        ):
            logger.warning(
                "skipping %s: %d ch / %d bytes / %d Hz does not match the track",
                source.name, clip.getnchannels(), clip.getsampwidth(),
                clip.getframerate(),
            )
            return 0.0

        out.writeframes(clip.readframes(clip.getnframes()))
        return clip.getnframes() / clip.getframerate()


def mux(video: Path, audio: Path, destination: Path) -> Path:
    """Put the audio track onto the video without re-encoding the picture.

    `-c:v copy` matters: the frames were rendered deterministically and
    re-encoding them here would undo that for no benefit. Only the audio
    is encoded, to AAC, which is what browsers expect in an MP4.
    """
    from imageio_ffmpeg import get_ffmpeg_exe

    command = [
        get_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video),
        "-i", str(audio),
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "128k",
        # The track is built to the video's length, but -shortest makes
        # a rounding difference of a few frames harmless either way.
        "-shortest",
        "-movflags", "+faststart",
        str(destination),
    ]

    finished = subprocess.run(command, capture_output=True, text=True)
    if finished.returncode != 0 or not destination.exists():
        raise CompositionError(
            f"muxing failed (exit {finished.returncode}): "
            f"{finished.stderr.strip()[:400]}"
        )
    return destination


def has_audio_stream(path: Path) -> bool:
    """Whether a finished file actually carries sound.

    Asks ffmpeg rather than trusting that the mux succeeded, because
    'the command exited 0' and 'the file has an audio track' are
    different claims.
    """
    from imageio_ffmpeg import get_ffmpeg_exe

    finished = subprocess.run(
        [get_ffmpeg_exe(), "-hide_banner", "-i", str(path)],
        capture_output=True, text=True,
    )
    return "Audio:" in finished.stderr
