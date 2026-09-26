"""Tests for asynchronous rendering: job lifecycle, status, and storage.

The rules under test:

  - /learn returns without waiting for a video
  - a job walks queued -> rendering -> ready, or -> failed
  - polling never starts work, and never starts a second render
  - a URL appears only once the file behind it is complete
  - a failed video leaves the rest of the lesson untouched
  - no Gemini, no real speech engine, no network

Rendering is faked for the lifecycle tests — what is being checked is
the job machinery, not the encoder, which has its own suite.

Run:  .venv/Scripts/python.exe tests/test_video_jobs.py
"""

import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient

import main
from app.models.learning import LessonElement, LessonScene, VisualLesson
from app.models.video import VIDEO_FAILED_MESSAGE, LessonVideo
from app.orchestration import orchestrator
from app.services import lesson_video, video_jobs, video_storage
from app.services.video_jobs import InlineVideoJobs, VideoJobs
from app.services.video_storage import LocalVideoStorage, video_id_for


def lesson(title="A Job Lesson"):
    return VisualLesson(
        title=title,
        introduction="An introduction to the lesson.",
        scenes=[
            LessonScene(
                scene_id="one", purpose="setup",
                elements=[LessonElement(id="c1", kind="array", value="4")],
                caption="First.", narration="The first narration.",
            ),
            LessonScene(
                scene_id="two", purpose="step",
                elements=[LessonElement(id="c1", kind="array", value="4",
                                        state="highlighted")],
                caption="Second.", narration="The second narration.",
            ),
        ],
    )


def temp_storage():
    directory = Path(tempfile.mkdtemp(prefix="mentor-jobs-"))
    video_storage.use_storage(LocalVideoStorage(directory))
    return directory


class FakeBuild:
    """Stands in for the whole render-and-publish step.

    Counts calls, so a test can prove polling did not cause another one,
    and can be told to block or to fail.
    """

    def __init__(self, fail=False, gate: threading.Event | None = None):
        self.calls = 0
        self.lessons: list[VisualLesson] = []
        self.fail = fail
        self.gate = gate

    def __call__(self, built, config=None):
        self.calls += 1
        self.lessons.append(built)
        if self.gate is not None:
            self.gate.wait(timeout=10)
        job_id = video_id_for(built)
        if self.fail:
            return LessonVideo(job_id=job_id, status="failed",
                               error=VIDEO_FAILED_MESSAGE)
        # Publish a real (tiny) file so exists() behaves as in production.
        scratch = Path(tempfile.mkdtemp())
        source = scratch / "out.mp4"
        source.write_bytes(b"\x00\x00\x00 ftypisom fake but non-empty")
        url = video_storage.storage.publish(source, job_id)
        shutil.rmtree(scratch, ignore_errors=True)
        return LessonVideo(job_id=job_id, status="ready", video_url=url,
                           duration_seconds=4.0)


def with_fake_build(fake):
    """Swap the build step the job runner calls."""
    original = lesson_video.build_lesson_video
    lesson_video.build_lesson_video = fake
    return original


def client():
    """Signed in, because /video-jobs is scoped to whoever is asking.

    These tests are about job state, not about authentication. The user
    is fixed so the route's ownership check sees the same learner that
    submitted the job.
    """
    from authenticated import sign_in

    return sign_in()


def rejects(call, exception, fragment):
    try:
        call()
    except exception as exc:
        assert fragment in str(exc), (fragment, str(exc))
    else:
        raise AssertionError(f"expected rejection: {fragment}")


# --------------------------------------------------------------------------
# lifecycle
# --------------------------------------------------------------------------

def test_a_job_starts_queued_and_the_caller_does_not_wait():
    """§27 — /learn must not hold a request open for an encode."""
    directory = temp_storage()
    gate = threading.Event()
    fake = FakeBuild(gate=gate)
    original = with_fake_build(fake)
    runner = video_jobs.use_jobs(VideoJobs())
    try:
        started = time.monotonic()
        video = video_jobs.jobs.submit(lesson())
        elapsed = time.monotonic() - started

        assert video.status == "queued"
        assert video.video_url is None
        assert elapsed < 1.0, f"submit blocked for {elapsed:.2f}s"
    finally:
        gate.set()
        video_jobs.jobs.wait(video.job_id)
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


def test_a_job_reaches_ready_with_a_url():
    directory = temp_storage()
    fake = FakeBuild()
    original = with_fake_build(fake)
    runner = video_jobs.use_jobs(VideoJobs())
    try:
        submitted = video_jobs.jobs.submit(lesson())
        settled = video_jobs.jobs.wait(submitted.job_id)

        assert settled.status == "ready"
        assert settled.video_url == f"/videos/{submitted.job_id}.mp4"
        assert fake.calls == 1
    finally:
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


def test_a_job_passes_through_rendering():
    """The intermediate state is observable, not skipped."""
    directory = temp_storage()
    gate = threading.Event()
    fake = FakeBuild(gate=gate)
    original = with_fake_build(fake)
    runner = video_jobs.use_jobs(VideoJobs())
    try:
        submitted = video_jobs.jobs.submit(lesson())

        seen = None
        for _ in range(200):
            current = video_jobs.jobs.get(submitted.job_id)
            if current.status == "rendering":
                seen = current
                break
            time.sleep(0.01)

        assert seen is not None, "the job never reported rendering"
        assert seen.video_url is None, "no URL while it is still rendering"
    finally:
        gate.set()
        video_jobs.jobs.wait(submitted.job_id)
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


def test_a_failing_render_reaches_failed_with_a_safe_message():
    directory = temp_storage()
    original = with_fake_build(FakeBuild(fail=True))
    runner = video_jobs.use_jobs(VideoJobs())
    try:
        submitted = video_jobs.jobs.submit(lesson())
        settled = video_jobs.jobs.wait(submitted.job_id)

        assert settled.status == "failed"
        assert settled.video_url is None
        assert settled.error == VIDEO_FAILED_MESSAGE
    finally:
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


def test_a_crashing_render_is_caught_by_the_job_runner():
    """Belt and braces: even an exception becomes a status."""
    directory = temp_storage()

    def _explode(built, config=None):
        raise RuntimeError("C:\\secret\\path exploded with KEY=abc")

    original = with_fake_build(_explode)
    runner = video_jobs.use_jobs(VideoJobs())
    try:
        submitted = video_jobs.jobs.submit(lesson())
        settled = video_jobs.jobs.wait(submitted.job_id)

        assert settled.status == "failed"
        assert "secret" not in (settled.error or "")
        assert "abc" not in (settled.error or "")
    finally:
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


# --------------------------------------------------------------------------
# duplicate protection
# --------------------------------------------------------------------------

def test_submitting_the_same_lesson_twice_renders_once():
    """§35 — a reload or a retry must not double the work."""
    directory = temp_storage()
    gate = threading.Event()
    fake = FakeBuild(gate=gate)
    original = with_fake_build(fake)
    runner = video_jobs.use_jobs(VideoJobs())
    try:
        first = video_jobs.jobs.submit(lesson())
        second = video_jobs.jobs.submit(lesson())

        assert first.job_id == second.job_id
        gate.set()
        video_jobs.jobs.wait(first.job_id)
        assert fake.calls == 1, f"rendered {fake.calls} times"
    finally:
        gate.set()
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


def test_polling_never_starts_a_render():
    """Asking how a job is going is not asking for one."""
    directory = temp_storage()
    fake = FakeBuild()
    original = with_fake_build(fake)
    runner = video_jobs.use_jobs(InlineVideoJobs())
    try:
        submitted = video_jobs.jobs.submit(lesson())
        web = client()
        for _ in range(12):
            response = web.get(f"/video-jobs/{submitted.job_id}")
            assert response.status_code == 200

        assert fake.calls == 1, f"polling caused {fake.calls} renders"
    finally:
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


def test_an_already_stored_video_is_never_re_rendered():
    directory = temp_storage()
    fake = FakeBuild()
    original = with_fake_build(fake)
    runner = video_jobs.use_jobs(InlineVideoJobs())
    try:
        built = lesson()
        video_jobs.jobs.submit(built)
        assert fake.calls == 1

        # a fresh runner, as after a restart: the file is still there
        video_jobs.use_jobs(InlineVideoJobs())
        again = video_jobs.jobs.submit(built)

        assert again.status == "ready"
        assert fake.calls == 1, "a stored video was rendered again"
    finally:
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


def test_two_different_lessons_get_two_jobs():
    directory = temp_storage()
    fake = FakeBuild()
    original = with_fake_build(fake)
    runner = video_jobs.use_jobs(InlineVideoJobs())
    try:
        one = video_jobs.jobs.submit(lesson("First"))
        two = video_jobs.jobs.submit(lesson("Second"))
        assert one.job_id != two.job_id
        assert fake.calls == 2
    finally:
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


# --------------------------------------------------------------------------
# the status endpoint
# --------------------------------------------------------------------------

def test_the_status_endpoint_reports_every_state():
    directory = temp_storage()
    runner = video_jobs.use_jobs(InlineVideoJobs())
    web = client()
    try:
        original = with_fake_build(FakeBuild())
        ready = video_jobs.jobs.submit(lesson("Ready One"))
        body = web.get(f"/video-jobs/{ready.job_id}").json()
        assert body["status"] == "ready"
        assert body["video_url"].startswith("/videos/")
        lesson_video.build_lesson_video = original

        original = with_fake_build(FakeBuild(fail=True))
        failed = video_jobs.jobs.submit(lesson("Failed One"))
        response = web.get(f"/video-jobs/{failed.job_id}")
        assert response.status_code == 200, "a failed job is not an HTTP error"
        body = response.json()
        assert body["status"] == "failed"
        assert body["error"] == VIDEO_FAILED_MESSAGE
        assert body["video_url"] is None
        lesson_video.build_lesson_video = original
    finally:
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


def test_an_unknown_job_is_a_404():
    assert client().get("/video-jobs/no-such-job").status_code == 404


def test_polling_a_job_requires_authentication():
    """The status of somebody's render is not public information."""
    from authenticated import sign_out

    sign_out()
    try:
        assert TestClient(main.app).get(
            "/video-jobs/anything").status_code == 401
    finally:
        client()


def test_the_status_endpoint_leaks_nothing():
    directory = temp_storage()
    original = with_fake_build(FakeBuild(fail=True))
    runner = video_jobs.use_jobs(InlineVideoJobs())
    try:
        failed = video_jobs.jobs.submit(lesson())
        body = client().get(f"/video-jobs/{failed.job_id}").text

        for secret in ("Traceback", "C:\\", "/Users/", ".py", "GEMINI",
                       "TTS_API_KEY", "generated_videos"):
            assert secret not in body, secret
    finally:
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


def test_a_job_id_is_not_a_path():
    """The handle is safe to put in a URL because it cannot be a path."""
    import re

    for title in ("../../etc/passwd", "C:\\evil", "a/b/c"):
        assert re.fullmatch(r"[a-z0-9][a-z0-9-]*", video_id_for(lesson(title)))


# --------------------------------------------------------------------------
# the learning session survives everything
# --------------------------------------------------------------------------

def install_agent_stubs():
    """Stub the agents so /learn needs no model, only the job layer."""
    from app.models.learning import (
        Assessment, AssessmentQuestion, AnswerOption, ConceptAnalysis,
        ConceptExplanation, LearningPlan,
    )

    concept = ConceptAnalysis(
        concept="Binary Search", difficulty="beginner", prerequisites=[],
        subtopics=[], learning_objective="Understand it.",
    )
    explanation = ConceptExplanation(
        title="Binary Search",
        overview="A long enough overview to clear the validation floor here.",
        why_it_matters="Checking every element in turn is slow on large input.",
        key_idea="Comparing the middle element rules out one whole half.",
        how_it_works=["Look.", "Compare.", "Repeat."],
        example="Searching for 7 in 2, 4, 7, 9 lands on 7 after two looks.",
        important_points=["It must be sorted.", "Halving gives log n."],
    )
    question = AssessmentQuestion(
        question="Why?",
        options=[AnswerOption(id="A", text="right"),
                 AnswerOption(id="B", text="wrong")],
        correct_option_id="A", answer_explanation="Because.",
        type="conceptual", difficulty="beginner",
    )

    orchestrator.analyze_concept = lambda prompt: concept
    orchestrator.create_concept_explanation = (
        lambda c, learner_context=None, concept_context=None: explanation
    )
    orchestrator.create_learning_plan = (
        lambda c, learner_context=None, concept_context=None,
        raise_difficulty_to=None, reteach_misconception=None,
        avoid_explanation_style=None: LearningPlan(
            steps=["one"], explanation_style="visual", estimated_steps=1)
    )
    orchestrator.create_visual_lesson = (
        lambda c, p, explanation_style=None, target_misconception=None,
        difficulty=None, adaptation_action=None: lesson("Session Lesson")
    )
    orchestrator.create_assessment = (
        lambda c, p, v, explanation=None, concept_context=None:
        Assessment(questions=[question, question])
    )


def test_learn_returns_a_queued_job_and_a_complete_lesson():
    """§34 — the learner has a whole lesson before the video exists."""
    directory = temp_storage()
    gate = threading.Event()
    original = with_fake_build(FakeBuild(gate=gate))
    runner = video_jobs.use_jobs(VideoJobs())
    try:
        install_agent_stubs()
        from app.services.learner_model import reset
        reset()

        session = orchestrator.build_learning_session("L001", "Explain it")

        assert session.video.status in ("queued", "rendering")
        assert session.video.video_url is None
        # and everything that does not depend on the video is present
        assert session.explanation.how_it_works
        assert session.plan.steps
        assert session.assessment.questions
        assert session.visual_explanation.steps
    finally:
        gate.set()
        video_jobs.jobs.wait(session.video.job_id)
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


def test_a_failed_job_still_leaves_a_usable_session():
    directory = temp_storage()
    original = with_fake_build(FakeBuild(fail=True))
    runner = video_jobs.use_jobs(InlineVideoJobs())
    try:
        install_agent_stubs()
        from app.services.learner_model import reset
        reset()

        session = orchestrator.build_learning_session("L001", "Explain it")

        assert session.video.status == "failed"
        assert session.explanation.how_it_works
        assert session.assessment.questions
    finally:
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


# --------------------------------------------------------------------------
# isolation
# --------------------------------------------------------------------------

def test_the_job_layer_never_calls_gemini():
    import ast

    source = Path(video_jobs.__file__).read_text(encoding="utf-8")
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
    assert not any("gemini" in name for name in imported), imported


def test_a_background_render_trips_no_gemini_guard():
    from no_database import install as close_database
    from no_gemini import install as close_gemini

    close_gemini()
    close_database()
    directory = temp_storage()
    original = with_fake_build(FakeBuild())
    runner = video_jobs.use_jobs(VideoJobs())
    try:
        submitted = video_jobs.jobs.submit(lesson("Guarded Job"))
        settled = video_jobs.jobs.wait(submitted.job_id)
        assert settled.status == "ready", settled.error
    finally:
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


def test_the_job_layer_goes_through_the_tts_abstraction():
    """It calls build_lesson_video, which narrates; it knows no provider."""
    source = Path(video_jobs.__file__).read_text(encoding="utf-8")
    for vendor in ("pyttsx3", "elevenlabs", "openai", "api_key"):
        assert vendor not in source, vendor

    builder = Path(lesson_video.__file__).read_text(encoding="utf-8")
    assert "video_composer.narrate" in builder


def test_storage_is_reached_only_through_the_abstraction():
    """§32 — nothing constructs a video path by hand."""
    import ast

    for module in (lesson_video, video_jobs):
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
        assert "generated_videos" not in code, module.__name__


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
