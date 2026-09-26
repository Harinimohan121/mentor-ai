"""Tests for narration: synthesis, timing, and muxing audio onto video.

The rules under test:

  - narration text reaches the TTS boundary and nothing below it knows
    which provider is behind that boundary
  - scene timing follows measured audio, not a character count
  - a narrated lesson really carries an audio stream
  - speech that fails costs the lesson its voice and nothing else
  - no test ever reaches a real provider, a network, or Gemini

Everything here uses a fake voice. The real ones are a stand-in that
writes silence and an adapter for the operating system's own engine;
neither is exercised, because a test suite that depends on a speech
engine being installed is a test suite that fails on someone else's
machine.

Run:  .venv/Scripts/python.exe tests/test_narration.py
"""

import os
import shutil
import struct
import sys
import tempfile
import wave
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.models.learning import LessonElement, LessonScene, VisualLesson
from app.services import lesson_video, tts, video_composer, video_storage
from app.services.tts import (
    CHANNELS,
    SAMPLE_RATE,
    SAMPLE_WIDTH,
    SilentSpeech,
    SpeechClip,
    resolve_speech,
    standin_duration,
    wav_duration,
    write_silence,
)
from app.services.video_composer import build_track, narrate
from app.services.video_layout import VideoRenderConfig, build_timeline
from app.services.video_storage import LocalVideoStorage, video_id_for

TINY = VideoRenderConfig(
    width=320, height=180, fps=6,
    min_scene_seconds=0.2, max_scene_seconds=4.0,
    narration_chars_per_second=10_000.0, fade_seconds=0.2,
    margin=12, title_band_height=24, caption_band_height=44,
    cell_width=34, cell_height=30, cell_gap=6,
    attachment_gap=6, attached_height=14,
    title_size=10, caption_size=12, caption_key_size=13,
    cell_size=14, text_size=12, attached_size=9,
)


# --------------------------------------------------------------------------
# fixtures
# --------------------------------------------------------------------------

def lesson(narrations=("The first line.", "The second line."),
           title="Narrated Lesson"):
    return VisualLesson(
        title=title,
        introduction="An introduction to the lesson.",
        scenes=[
            LessonScene(
                scene_id=f"s{index}",
                purpose="setup" if index == 0 else "step",
                elements=[LessonElement(id="c1", kind="array", value="4")],
                caption=f"Caption {index}.",
                narration=text,
            )
            for index, text in enumerate(narrations)
        ],
    )


class FakeSpeech:
    """A voice that writes a real, audible tone of a chosen length.

    A tone rather than silence, so a test can tell the difference
    between 'the audio track is present' and 'the audio track is
    there but empty'. Records what it was asked to say, so the tests
    can check the narration actually reached the boundary.
    """

    name = "fake"

    def __init__(self, seconds=1.0, fail_on=()):
        self.seconds = seconds
        self.fail_on = set(fail_on)
        self.spoken: list[str] = []

    def synthesize(self, text: str, destination: Path) -> SpeechClip:
        self.spoken.append(text)
        if text in self.fail_on:
            raise RuntimeError("this voice refuses to say that")

        frames = int(self.seconds * SAMPLE_RATE)
        with wave.open(str(destination), "wb") as handle:
            handle.setnchannels(CHANNELS)
            handle.setsampwidth(SAMPLE_WIDTH)
            handle.setframerate(SAMPLE_RATE)
            handle.writeframes(b"".join(
                struct.pack("<h", int(8000 * ((index // 40) % 2 * 2 - 1)))
                for index in range(frames)
            ))
        return SpeechClip(destination, self.seconds, is_speech=True)


class ExplodingSpeech:
    name = "exploding"

    def synthesize(self, text: str, destination: Path) -> SpeechClip:
        raise RuntimeError("TTS_API_KEY=sk-secret rejected by provider.example")


def workspace():
    return Path(tempfile.mkdtemp(prefix="mentor-narration-"))


def temp_storage():
    directory = Path(tempfile.mkdtemp(prefix="mentor-store-"))
    video_storage.use_storage(LocalVideoStorage(directory))
    return directory


# --------------------------------------------------------------------------
# the boundary
# --------------------------------------------------------------------------

def test_narration_text_reaches_the_tts_boundary():
    """§25 — what the agent wrote is what gets spoken."""
    voice = FakeSpeech()
    place = workspace()
    try:
        narrate(lesson(("Say this first.", "Then say this.")), place, voice)
        assert voice.spoken == ["Say this first.", "Then say this."]
    finally:
        shutil.rmtree(place, ignore_errors=True)


def test_the_caption_is_never_sent_to_the_voice():
    """§22 — caption is on screen, narration is spoken. Not interchangeable."""
    voice = FakeSpeech()
    place = workspace()
    try:
        narrate(lesson(), place, voice)
        assert not any("Caption" in said for said in voice.spoken)
    finally:
        shutil.rmtree(place, ignore_errors=True)


def test_nothing_below_the_boundary_knows_the_provider():
    """The composer and renderer must not name a vendor or a voice."""
    import ast

    for module in (video_composer, lesson_video):
        source = Path(module.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            body = getattr(node, "body", None)
            if isinstance(body, list) and body:
                first = body[0]
                if (isinstance(first, ast.Expr)
                        and isinstance(first.value, ast.Constant)
                        and isinstance(first.value.value, str)):
                    body.pop(0)
        code = ast.unparse(tree)
        for vendor in ("elevenlabs", "openai", "azure", "polly", "gtts",
                       "pyttsx3", "api_key", "TTS_API_KEY"):
            assert vendor not in code, f"{module.__name__} names {vendor}"


def test_the_default_voice_is_the_silent_standin():
    """Tests and a fresh install must not depend on a speech engine."""
    assert isinstance(resolve_speech("silent"), SilentSpeech)
    assert isinstance(resolve_speech("anything-unknown"), SilentSpeech)


def test_system_speech_falls_back_rather_than_failing():
    """A missing engine costs narration, not the video."""
    voice = resolve_speech("system")
    assert voice is not None
    assert voice.name in ("system", "silent")


def test_the_silent_standin_produces_a_valid_timed_wav():
    place = workspace()
    try:
        clip = SilentSpeech().synthesize("A sentence to time.", place / "a.wav")
        assert clip.path.is_file()
        assert clip.is_speech is False, "silence must not claim to be speech"
        assert abs(wav_duration(clip.path) - clip.duration_seconds) < 0.05
    finally:
        shutil.rmtree(place, ignore_errors=True)


def test_the_standin_duration_grows_with_the_text_and_is_clamped():
    assert standin_duration("Short.") < standin_duration("A much longer line. " * 5)
    assert standin_duration("") >= tts.STANDIN_MIN_SECONDS
    assert standin_duration("x" * 100_000) == tts.STANDIN_MAX_SECONDS


# --------------------------------------------------------------------------
# timing follows the audio
# --------------------------------------------------------------------------

def test_scene_timing_follows_measured_audio_not_character_count():
    """§21 — the placeholder heuristic is replaced once audio exists."""
    built = lesson(("Tiny.", "A very much longer narration line indeed."))

    estimated = build_timeline(built, TINY)
    measured = build_timeline(built, TINY, {"s0": 3.0, "s1": 1.0})

    assert [t.hold_seconds for t in measured] == [3.0, 1.0]
    assert [t.hold_seconds for t in measured] != [
        t.hold_seconds for t in estimated
    ]


def test_a_scene_without_measured_audio_keeps_the_estimate():
    built = lesson()
    timeline = build_timeline(built, TINY, {"s0": 3.0})
    assert timeline[0].hold_seconds == 3.0
    assert timeline[1].hold_seconds == build_timeline(built, TINY)[1].hold_seconds


def test_a_very_short_clip_still_gets_the_minimum_hold():
    """A three-word scene must not be a flash."""
    timeline = build_timeline(lesson(), TINY, {"s0": 0.01, "s1": 0.01})
    assert all(t.hold_seconds == TINY.min_scene_seconds for t in timeline)


def test_measured_timing_reaches_the_renderer():
    from app.services.video_renderer import frame_count

    built = lesson()
    short = frame_count(built, TINY, {"s0": 0.5, "s1": 0.5})
    long = frame_count(built, TINY, {"s0": 3.0, "s1": 3.0})
    assert long > short, "a longer narration must produce more frames"


# --------------------------------------------------------------------------
# the audio track
# --------------------------------------------------------------------------

def test_the_track_matches_the_video_timeline():
    """Built to the same arithmetic the renderer used, not to luck."""
    place = workspace()
    try:
        built = lesson()
        narration = narrate(built, place, FakeSpeech(seconds=1.0))
        track = build_track(built, narration, TINY, place / "track.wav")

        timeline = build_timeline(built, TINY, narration.scene_durations())
        expected = sum(t.hold_seconds + t.fade_in_seconds for t in timeline)

        assert abs(wav_duration(track) - expected) < 0.05, (
            wav_duration(track), expected
        )
    finally:
        shutil.rmtree(place, ignore_errors=True)


def test_narration_starts_after_the_fade_not_during_it():
    """A line that begins mid-dissolve is a line nobody hears the start of."""
    place = workspace()
    try:
        built = lesson()
        narration = narrate(built, place, FakeSpeech(seconds=1.0))
        track = build_track(built, narration, TINY, place / "track.wav")

        with wave.open(str(track), "rb") as handle:
            frames = handle.readframes(handle.getnframes())

        # The second scene fades in; the samples during that fade are
        # silence, and the speech begins only after it.
        timeline = build_timeline(built, TINY, narration.scene_durations())
        fade_start = timeline[0].hold_seconds
        offset = int(fade_start * SAMPLE_RATE) * SAMPLE_WIDTH
        during_fade = frames[offset: offset + int(0.1 * SAMPLE_RATE) * SAMPLE_WIDTH]
        assert set(during_fade) == {0}, "something is spoken over the fade"
    finally:
        shutil.rmtree(place, ignore_errors=True)


def test_a_clip_in_the_wrong_format_is_skipped_not_written_as_noise():
    place = workspace()
    try:
        built = lesson(("One.",))
        odd = place / "odd.wav"
        with wave.open(str(odd), "wb") as handle:
            handle.setnchannels(2)
            handle.setsampwidth(1)
            handle.setframerate(8000)
            handle.writeframes(b"\x7f" * 4000)

        from app.services.video_composer import Narration

        narration = Narration(
            clips={"s0": SpeechClip(odd, 0.5, True)}, track=None, is_speech=True
        )
        track = build_track(built, narration, TINY, place / "t.wav")

        with wave.open(str(track), "rb") as handle:
            assert set(handle.readframes(handle.getnframes())) == {0}
    finally:
        shutil.rmtree(place, ignore_errors=True)


# --------------------------------------------------------------------------
# a narrated video, end to end
# --------------------------------------------------------------------------

def test_a_narrated_lesson_produces_an_mp4_with_an_audio_stream():
    """§25 — the audio really is attached, checked by asking ffmpeg."""
    directory = temp_storage()
    previous = tts.use_speech(FakeSpeech(seconds=0.8))
    try:
        built = lesson(title="Narrated End To End")
        video = lesson_video.build_lesson_video(built, config=TINY)

        assert video.status == "ready", video.error
        assert video.has_audio is True

        stored = directory / f"{video_id_for(built)}.mp4"
        assert stored.is_file() and stored.stat().st_size > 0
        assert video_composer.has_audio_stream(stored)
    finally:
        tts.use_speech(previous)
        shutil.rmtree(directory, ignore_errors=True)


def test_the_silent_standin_produces_a_valid_silent_mp4():
    """§23 — no voice configured is a usable lesson, not a failure."""
    directory = temp_storage()
    previous = tts.use_speech(SilentSpeech())
    try:
        built = lesson(title="Silent End To End")
        video = lesson_video.build_lesson_video(built, config=TINY)

        assert video.status == "ready", video.error
        assert video.has_audio is False
        stored = directory / f"{video_id_for(built)}.mp4"
        assert stored.is_file() and stored.stat().st_size > 0
    finally:
        tts.use_speech(previous)
        shutil.rmtree(directory, ignore_errors=True)


def test_a_voice_that_throws_still_yields_a_playable_video():
    directory = temp_storage()
    previous = tts.use_speech(ExplodingSpeech())
    try:
        built = lesson(title="Exploding Voice")
        video = lesson_video.build_lesson_video(built, config=TINY)

        assert video.status == "ready", "TTS failure must not fail the video"
        assert video.has_audio is False
        assert (directory / f"{video_id_for(built)}.mp4").is_file()
    finally:
        tts.use_speech(previous)
        shutil.rmtree(directory, ignore_errors=True)


def test_a_provider_error_never_reaches_the_learner():
    directory = temp_storage()
    previous = tts.use_speech(ExplodingSpeech())
    try:
        video = lesson_video.build_lesson_video(
            lesson(title="Leak Check"), config=TINY
        )
        rendered = video.model_dump_json()
        for secret in ("sk-secret", "TTS_API_KEY", "provider.example",
                       "Traceback"):
            assert secret not in rendered, secret
    finally:
        tts.use_speech(previous)
        shutil.rmtree(directory, ignore_errors=True)


def test_one_scene_failing_leaves_the_others_spoken():
    place = workspace()
    try:
        voice = FakeSpeech(seconds=1.0, fail_on={"The second line."})
        narration = narrate(lesson(), place, voice)

        assert narration.is_speech is True, "the rest of the lesson still speaks"
        assert narration.clips["s0"].is_speech is True
        assert narration.clips["s1"].is_speech is False
        # and the failed scene still has a duration, so timing holds
        assert narration.clips["s1"].duration_seconds > 0
    finally:
        shutil.rmtree(place, ignore_errors=True)


def test_muxing_does_not_re_encode_the_picture():
    """The frames were rendered deterministically; keep them that way."""
    import ast

    source = Path(video_composer.__file__).read_text(encoding="utf-8")
    assert '"-c:v", "copy"' in source


def test_the_lesson_model_still_carries_nothing_about_audio():
    """§18 — no provider, voice, codec or duration in the semantic model."""
    for model in (VisualLesson, LessonScene, LessonElement):
        fields = set(model.model_fields)
        for banned in ("audio", "audio_url", "voice", "tts", "duration",
                       "codec", "provider", "sample_rate"):
            assert banned not in fields, f"{model.__name__} has {banned}"


def test_no_gemini_call_happens_while_narrating_or_rendering():
    from no_database import install as close_database
    from no_gemini import install as close_gemini

    close_gemini()
    close_database()
    directory = temp_storage()
    previous = tts.use_speech(FakeSpeech(seconds=0.5))
    try:
        video = lesson_video.build_lesson_video(
            lesson(title="Guarded Narration"), config=TINY
        )
        assert video.status == "ready", video.error
    finally:
        tts.use_speech(previous)
        shutil.rmtree(directory, ignore_errors=True)


def test_the_test_suite_never_uses_a_real_voice():
    """The configured default must be the stand-in, not a live engine."""
    from app.config import settings

    assert settings.tts_provider in ("silent", "system")
    assert isinstance(tts.speech, (SilentSpeech, FakeSpeech, ExplodingSpeech)) or (
        tts.speech.name in ("silent", "fake", "exploding")
    )


if __name__ == "__main__":
    from no_gemini import install

    install()

    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failures = 0
    for test in tests:
        try:
            test()
        except AssertionError as exc:
            failures += 1
            print(f"[FAIL] {test.__name__}\n       {exc}")
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"[ERROR] {test.__name__}\n        {type(exc).__name__}: {exc}")
        else:
            print(f"[PASS] {test.__name__}")
    print(f"\n{len(tests) - failures}/{len(tests)} passed")
    sys.exit(1 if failures else 0)
