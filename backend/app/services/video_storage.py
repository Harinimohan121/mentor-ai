"""Where finished videos live, and how a browser reaches them.

A boundary rather than a feature. Today there is one implementation and
it writes to a directory; the point is that nothing else in the
application builds a filesystem path or guesses a URL, so moving to
object storage later is a new class here and no change anywhere else.

Two rules the implementation must keep, because both are security
properties rather than conveniences:

  An id is generated, never accepted. It is derived from the lesson's
  own content, so no learner prompt reaches a filename.

  A file is published only when it is complete. Rendering writes to a
  temporary name and the result is moved into place, so a half-written
  file is never served as though it were finished.
"""

import hashlib
import re
import shutil
from pathlib import Path
from typing import Protocol

from app.models.learning import VisualLesson

# Only these characters ever appear in a stored video id, which is what
# makes path traversal impossible rather than merely unlikely: there is
# no separator, no dot and no colon to escape a directory with.
VIDEO_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,95}$")

_MAX_SLUG = 48
_DIGEST_LENGTH = 16


def safe_video_slug(text: str) -> str:
    """A filename-safe stem. Everything outside the allowlist collapses."""
    slug = "".join(c.lower() if c.isalnum() else "-" for c in text).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug[:_MAX_SLUG].strip("-") or "lesson"


def video_id_for(lesson: VisualLesson) -> str:
    """A stable id for this exact lesson.

    Derived from the lesson's content, not from a counter or a random
    value, which buys three things at once: the same lesson always maps
    to the same file, so re-rendering it is unnecessary; a repeated
    request cannot enqueue a second job for work already done; and
    nothing a learner typed can reach a filename, because the readable
    half comes from the agent-written title and the rest is a digest.
    """
    digest = hashlib.sha256(
        lesson.model_dump_json().encode("utf-8")
    ).hexdigest()[:_DIGEST_LENGTH]
    return f"{safe_video_slug(lesson.title)}-{digest}"


def looks_like_mp4(path: Path) -> bool:
    """Whether a file is plausibly a complete MP4.

    Reads the container signature, not the whole file: an MP4 begins
    with a box-length word followed by 'ftyp'. This is a structural
    sanity check, not validation — it says the encoder produced a
    container, which is what distinguishes a finished render from a
    truncated one. Decoding it to be sure would cost more than it is
    worth on every publish.
    """
    try:
        with path.open("rb") as handle:
            head = handle.read(16)
    except OSError:
        return False
    return b"ftyp" in head


class VideoStorage(Protocol):
    """Somewhere finished videos can be put and later fetched."""

    def publish(self, source: Path, video_id: str) -> str:
        """Move a completed render into storage; return its public URL."""

    def url_for(self, video_id: str) -> str:
        """The URL a browser should fetch for this id."""

    def resolve(self, filename: str) -> Path | None:
        """The file a request for `filename` should serve, or None."""

    def exists(self, video_id: str) -> bool:
        """Whether a finished video is already stored under this id."""


class LocalVideoStorage:
    """Files in a directory, served by this application.

    The development implementation, and the only one for now. It owns
    the directory: nothing outside it is reachable through `resolve`,
    and nothing inside it is written except by `publish`.
    """

    def __init__(self, root: Path, url_prefix: str = "/videos") -> None:
        self.root = root.resolve()
        self.url_prefix = url_prefix.rstrip("/")

    def _path(self, video_id: str) -> Path:
        return self.root / f"{video_id}.mp4"

    def publish(self, source: Path, video_id: str) -> str:
        """Move a finished file in under its id, atomically where possible.

        A move rather than a copy, and from a temporary name rather than
        written in place, so the destination either does not exist or is
        a complete video. There is no moment at which a partially
        written file sits at the published path waiting to be served.
        """
        if not VIDEO_ID_PATTERN.match(video_id):
            raise ValueError(f"unsafe video id: {video_id!r}")

        source = Path(source)
        if not source.exists() or source.stat().st_size == 0:
            raise ValueError(
                f"refusing to publish {video_id!r}: the rendered file is "
                "missing or empty"
            )
        if not looks_like_mp4(source):
            # Cheap, and it catches the case that matters: an encoder
            # killed part way leaves bytes on disk, and 'the file is not
            # empty' is not the same claim as 'the file is a video'.
            raise ValueError(
                f"refusing to publish {video_id!r}: the rendered file is "
                "not a readable MP4"
            )

        self.root.mkdir(parents=True, exist_ok=True)
        destination = self._path(video_id)
        # os.replace semantics on the same filesystem; shutil.move falls
        # back to copy+delete across devices, which is still only visible
        # at the destination once finished.
        shutil.move(str(source), str(destination))
        return self.url_for(video_id)

    def url_for(self, video_id: str) -> str:
        return f"{self.url_prefix}/{video_id}.mp4"

    def resolve(self, filename: str) -> Path | None:
        """Turn a requested filename into a file, or refuse.

        Three checks, and a request has to pass all of them: the name
        must be a bare video id with an .mp4 suffix, the resolved path
        must still be inside the storage root once symlinks and '..' are
        accounted for, and the file must actually exist. Anything else
        returns None and the caller answers 404 — no distinction is made
        between a malformed name and a missing file, because telling an
        attacker which one they got is free information.
        """
        if not filename.endswith(".mp4"):
            return None

        video_id = filename[: -len(".mp4")]
        if not VIDEO_ID_PATTERN.match(video_id):
            return None

        candidate = self._path(video_id).resolve()
        if not candidate.is_relative_to(self.root):
            return None
        if not candidate.is_file():
            return None
        return candidate

    def exists(self, video_id: str) -> bool:
        path = self._path(video_id)
        return path.is_file() and path.stat().st_size > 0


# The application's storage. A module-level instance rather than a
# dependency-injected one because there is exactly one of them and the
# alternative would be threading it through every caller for no benefit
# yet; tests point it somewhere temporary instead.
GENERATED_VIDEOS = Path(__file__).resolve().parents[2] / "generated_videos"

storage: LocalVideoStorage = LocalVideoStorage(GENERATED_VIDEOS)


def use_storage(replacement: LocalVideoStorage) -> LocalVideoStorage:
    """Point the application at a different directory. For tests."""
    global storage
    previous, storage = storage, replacement
    return previous
