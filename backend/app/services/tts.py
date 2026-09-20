"""Turning a scene's narration into speech.

A boundary first and an implementation second. Nothing above this module
knows which provider is in use, and nothing below it knows what a lesson
is: a caller hands over a line of text and gets back a WAV file and its
duration. That is the whole contract.

Why a WAV and not an MP3: the composer concatenates clips and pads them
with silence to line up with the visuals, and raw PCM is the one format
that can be spliced with the standard library alone. Compression happens
once, in ffmpeg, when the final video is muxed.

Two implementations ship:

  SilentSpeech   the default, and what tests use. Produces correctly
                 formed silence of a plausible length. It is a timing
                 source, not a voice, and it says so — the resulting
                 video is silent, which is a real and usable lesson.

  SystemSpeech   real speech through whatever the operating system
                 already provides, when pyttsx3 is installed. No API
                 key, no quota, no network.

A third — a hosted provider — would be another class here and a config
value. Nothing else would change.
"""

from __future__ import annotations

import logging
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

logger = logging.getLogger(__name__)

# One channel at 22.05 kHz, 16-bit. Speech does not need stereo or a
# higher rate, and fixing the format here means every clip concatenates
# without resampling.
SAMPLE_RATE = 22_050
SAMPLE_WIDTH = 2
CHANNELS = 1

# Roughly how fast the stand-in assumes narration is spoken. Only the
# silent implementation uses it; a real voice reports its own length.
STANDIN_CHARS_PER_SECOND = 14.0
STANDIN_MIN_SECONDS = 1.2
STANDIN_MAX_SECONDS = 20.0


@dataclass(frozen=True)
class SpeechClip:
    """One synthesized line: where the audio is, and how long it runs."""

    path: Path
    duration_seconds: float
    is_speech: bool = True


class TextToSpeechService(Protocol):
    """Anything that can turn a line of narration into an audio file."""

    name: str

    def synthesize(self, text: str, destination: Path) -> SpeechClip:
        """Write `text` as audio to `destination` and describe the result."""


# --------------------------------------------------------------------------
# WAV helpers — no dependency, because PCM needs none
# --------------------------------------------------------------------------

def write_silence(destination: Path, seconds: float) -> None:
    """A correctly formed WAV of the requested length, containing nothing."""
    frames = max(0, int(round(seconds * SAMPLE_RATE)))
    with wave.open(str(destination), "wb") as handle:
        handle.setnchannels(CHANNELS)
        handle.setsampwidth(SAMPLE_WIDTH)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(b"\x00" * (frames * SAMPLE_WIDTH * CHANNELS))


def wav_duration(path: Path) -> float:
    """How long a WAV runs, read from its own header."""
    with wave.open(str(path), "rb") as handle:
        rate = handle.getframerate() or SAMPLE_RATE
        return handle.getnframes() / rate


def standin_duration(text: str) -> float:
    """How long this line would plausibly take to say.

    A stand-in for measurement, used only when nothing is actually
    speaking. Clamped so one runaway sentence cannot stall a lesson.
    """
    estimate = len(text) / STANDIN_CHARS_PER_SECOND
    return max(STANDIN_MIN_SECONDS, min(STANDIN_MAX_SECONDS, estimate))


# --------------------------------------------------------------------------
# implementations
# --------------------------------------------------------------------------

class SilentSpeech:
    """Correctly timed silence. The default, and what tests use.

    Deliberately not called a mock: it is the honest behaviour of a
    system with no voice configured. The lesson still gets scene timing
    derived from its narration, and the video is silent rather than
    absent.
    """

    name = "silent"

    def synthesize(self, text: str, destination: Path) -> SpeechClip:
        seconds = standin_duration(text)
        write_silence(destination, seconds)
        return SpeechClip(
            path=destination, duration_seconds=seconds, is_speech=False
        )


class SystemSpeech:
    """Real speech from the voice the operating system already has.

    Uses pyttsx3, which drives SAPI on Windows, NSSpeechSynthesizer on
    macOS and espeak on Linux. No key, no quota and no network, which
    makes it the right default for development — but it is not
    deterministic across machines, since it speaks in whatever voice is
    installed.

    Constructing this raises if pyttsx3 is absent, so `resolve_speech`
    can fall back rather than the application failing to import.
    """

    name = "system"

    def __init__(self) -> None:
        import pyttsx3  # noqa: F401 - presence is the check

        self._pyttsx3 = pyttsx3

    def synthesize(self, text: str, destination: Path) -> SpeechClip:
        # A fresh engine per clip. The driver holds state between runs
        # and reusing one across many saves is where pyttsx3 is known to
        # hang; a lesson has a handful of scenes, so the cost is fine.
        engine = self._pyttsx3.init()
        try:
            engine.save_to_file(text, str(destination))
            engine.runAndWait()
        finally:
            try:
                engine.stop()
            except Exception:  # noqa: BLE001 - teardown must not mask output
                pass

        if not destination.exists() or destination.stat().st_size == 0:
            raise RuntimeError("the speech engine produced no audio")

        return SpeechClip(
            path=destination,
            duration_seconds=wav_duration(destination),
            is_speech=True,
        )


def resolve_speech(preference: str) -> TextToSpeechService:
    """Pick an implementation from configuration.

    'system' falls back to silence rather than failing: a missing voice
    should cost the lesson its narration, not its video.
    """
    if preference == "system":
        try:
            return SystemSpeech()
        except Exception as exc:  # noqa: BLE001 - any import/driver problem
            logger.warning(
                "system speech unavailable (%s); lessons will be silent", exc
            )
            return SilentSpeech()
    return SilentSpeech()


# The application's narrator. Swapped wholesale in tests, which is why
# it is a module attribute rather than something constructed at each
# call site.
speech: TextToSpeechService = SilentSpeech()


def use_speech(replacement: TextToSpeechService) -> TextToSpeechService:
    """Install a different narrator. Returns the previous one."""
    global speech
    previous, speech = speech, replacement
    return previous


def configure_from_settings() -> None:
    """Choose the narrator named in configuration, once, at startup."""
    from app.config import settings

    use_speech(resolve_speech(settings.tts_provider))
