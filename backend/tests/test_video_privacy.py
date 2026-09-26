"""Why /videos can be public, asserted rather than asserted-in-prose.

`/videos/{filename}` is the one route with no authentication, and the
reason given for that is a claim about the files: their names are
digests of the lesson, their content is the lesson, and neither depends
on who asked. A claim like that is worth testing, because the moment it
stops being true the route stops being defensible — and nothing about
the route itself would change to say so.

So this file checks the claim, from four directions:

  the id is computed from the lesson and nothing else
  the lesson type cannot carry a learner, an email or an assessment
  the renderer is never handed a learner in the first place
  two learners asking for the same lesson get the same bytes

If a future change routes learner-specific text into a lesson, the
fourth of those still passes — the same lesson still renders the same —
but the honest position changes, which is why the README states what the
route does and does not guarantee rather than calling the URL private.

Also here: the traversal defence, because a public route is exactly
where that has to hold.
"""

import ast
import hashlib
import inspect
import os
import shutil
import sys
import tempfile
import textwrap
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from app.models.learning import (  # noqa: E402
    LessonElement,
    LessonScene,
    VisualLesson,
)
from app.services import lesson_video, video_jobs, video_storage  # noqa: E402
from app.services.video_storage import LocalVideoStorage, video_id_for  # noqa: E402

# Anything that would make a video a record about a person.
IDENTIFYING = ("learner_id", "user_id", "email", "assessment_id", "learner")


def lesson(title: str = "A Lesson") -> VisualLesson:
    def scene(number: int) -> LessonScene:
        return LessonScene(
            scene_id=f"s{number}",
            purpose="step",
            elements=[LessonElement(id="a", kind="array", value=str(number))],
            caption=f"caption {number}",
            narration=f"narration {number}",
        )

    return VisualLesson(
        title=title, introduction="intro", scenes=[scene(1), scene(2)]
    )


def code_of(module_path: str) -> str:
    """A module's code with its prose removed, lowercased.

    Docstrings talk about learners constantly — that is what they are
    for — so a substring search over the raw file says nothing. This
    strips them and leaves the code.
    """
    tree = ast.parse(Path(module_path).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)) and ast.get_docstring(node):
            node.body = node.body[1:]
    return ast.unparse(tree).lower()


# --------------------------------------------------------------------------
# the name
# --------------------------------------------------------------------------

def test_a_video_id_is_computed_from_the_lesson_and_nothing_else():
    assert list(inspect.signature(video_id_for).parameters) == ["lesson"]

    body = ast.parse(textwrap.dedent(inspect.getsource(video_id_for)))
    reads = {node.attr for node in ast.walk(body) if isinstance(node, ast.Attribute)}
    # Only the lesson's own title and its serialization are consulted.
    assert reads <= {"title", "model_dump_json", "encode", "sha256", "hexdigest"}, reads


def test_the_same_lesson_always_gets_the_same_id():
    assert video_id_for(lesson()) == video_id_for(lesson())
    assert video_id_for(lesson("One")) != video_id_for(lesson("Two"))


def test_a_video_id_is_the_digest_it_claims_to_be():
    built = lesson()
    digest = hashlib.sha256(built.model_dump_json().encode()).hexdigest()[:16]
    assert video_id_for(built).endswith(digest)


def test_no_identifier_can_reach_a_filename():
    """A learner id in a title would still not survive the slug.

    Belt and braces: the id is built from the agent-written title, and
    even if something put an address in one, what comes out is the
    allow-listed slug plus a digest — no separator, no dot, no colon.
    """
    hostile = lesson("learner@example.test / L001 ../../etc/passwd")
    identifier = video_id_for(hostile)

    assert "@" not in identifier
    assert "/" not in identifier and "\\\\" not in identifier
    assert ".." not in identifier
    assert video_storage.VIDEO_ID_PATTERN.match(identifier), identifier


# --------------------------------------------------------------------------
# the content
# --------------------------------------------------------------------------

def test_a_lesson_cannot_structurally_hold_a_learner():
    """Not "does not today" — cannot, because there is no field for it."""
    fields = set(VisualLesson.model_fields)
    fields |= set(LessonScene.model_fields)
    fields |= set(LessonElement.model_fields)

    for banned in IDENTIFYING:
        assert banned not in fields, f"a lesson can carry {banned}"


def test_the_rendering_pipeline_never_hears_about_a_learner():
    for module in ("app/services/video_renderer.py",
                   "app/services/video_layout.py",
                   "app/services/video_storage.py",
                   "app/services/video_composer.py"):
        code = code_of(module)
        for banned in IDENTIFYING:
            assert banned not in code, f"{module} mentions {banned}"


def test_the_learner_stops_at_the_job_runner():
    """request_lesson_video takes a learner; build_lesson_video does not.

    That boundary is the whole mechanism. Who asked decides which job
    row is written; it has no route into what gets drawn.
    """
    asking = inspect.signature(lesson_video.request_lesson_video).parameters
    rendering = inspect.signature(lesson_video.build_lesson_video).parameters

    assert "learner_id" in asking
    assert not any(banned in rendering for banned in IDENTIFYING), list(rendering)

    # And the call site passes only the lesson.
    code = code_of("app/services/video_jobs.py")
    assert "build_lesson_video(lesson)" in code, code[:200]


def test_two_learners_asking_for_one_lesson_get_one_file():
    """The claim, end to end: same lesson, same id, one render, one file."""
    directory = Path(tempfile.mkdtemp(prefix="mentor-privacy-"))
    previous_storage = video_storage.use_storage(LocalVideoStorage(directory))
    runner = video_jobs.use_jobs(video_jobs.InlineVideoJobs())
    original = lesson_video.build_lesson_video

    renders = []

    def fake(built, config=None):
        from app.models.video import LessonVideo

        renders.append(built)
        return LessonVideo(
            job_id=video_id_for(built), status="ready",
            video_url=f"/videos/{video_id_for(built)}.mp4",
        )

    lesson_video.build_lesson_video = fake
    try:
        alice = "00000000-0000-4000-8000-00000000000a"
        bob = "00000000-0000-4000-8000-00000000000b"

        first = video_jobs.jobs.submit(lesson(), learner_id=alice)
        second = video_jobs.jobs.submit(lesson(), learner_id=bob)

        assert first.job_id == second.job_id
        assert first.video_url == second.video_url
        # One render for both, because the work is identical.
        assert len(renders) == 1, f"{len(renders)} renders for one lesson"
        # And the renderer was handed the lesson, not a learner.
        assert isinstance(renders[0], VisualLesson)
    finally:
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        video_storage.use_storage(previous_storage)
        shutil.rmtree(directory, ignore_errors=True)


def test_both_learners_are_recorded_as_owners_of_a_shared_job():
    """The bug this replaced: the second asker used to erase the first.

    A job id is a digest, so two learners taught the same lesson share
    one job. Keeping only the most recent of them meant the earlier
    learner's row was never moved past 'queued' when the render
    finished, and they polled a status that would never change.
    """
    runner = video_jobs.use_jobs(video_jobs.InlineVideoJobs())
    original = lesson_video.build_lesson_video

    def fake(built, config=None):
        from app.models.video import LessonVideo

        return LessonVideo(
            job_id=video_id_for(built), status="ready",
            video_url=f"/videos/{video_id_for(built)}.mp4",
        )

    lesson_video.build_lesson_video = fake
    try:
        alice = "00000000-0000-4000-8000-00000000000a"
        bob = "00000000-0000-4000-8000-00000000000b"

        job = video_jobs.jobs.submit(lesson(), learner_id=alice)
        video_jobs.jobs.submit(lesson(), learner_id=bob)

        assert video_jobs.jobs.owners_of(job.job_id) == {alice, bob}
        assert video_jobs.jobs.is_owned_by(job.job_id, alice)
        assert video_jobs.jobs.is_owned_by(job.job_id, bob)
        assert not video_jobs.jobs.is_owned_by(job.job_id, "somebody-else")
    finally:
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)


# --------------------------------------------------------------------------
# the route
# --------------------------------------------------------------------------

def test_the_video_route_is_deliberately_public():
    """Stated here so that making it public is a decision, not a gap."""
    from app.auth.dependencies import get_current_user

    for route in main.app.routes:
        if getattr(route, "path", None) != "/videos/{filename}":
            continue
        dependencies = [d.call for d in route.dependant.dependencies]
        assert get_current_user not in dependencies
        break
    else:
        raise AssertionError("the video route was not found")


def test_a_public_route_still_refuses_to_leave_its_directory():
    directory = Path(tempfile.mkdtemp(prefix="mentor-traversal-"))
    previous = video_storage.use_storage(LocalVideoStorage(directory))
    try:
        (directory / "real-lesson-0123456789abcdef.mp4").write_bytes(
            b"\\x00\\x00\\x00\\x18ftypmp42" + b"\\x00" * 64
        )
        client = TestClient(main.app)

        assert client.get(
            "/videos/real-lesson-0123456789abcdef.mp4").status_code == 200

        for attempt in [
            "../../main.py", "..%2F..%2Fmain.py", "../.env", "..%2F.env",
            "....//....//main.py", "/etc/passwd", "C:\\\\Windows\\\\win.ini",
            "real-lesson-0123456789abcdef.mp4/../../.env",
            "nope.mp4", "real-lesson-0123456789abcdef", "%2e%2e%2f.env",
        ]:
            response = client.get(f"/videos/{attempt}")
            assert response.status_code == 404, (attempt, response.status_code)
    finally:
        video_storage.use_storage(previous)
        shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    from no_database import install as close_database
    from no_gemini import install as close_gemini

    close_gemini()
    close_database()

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
