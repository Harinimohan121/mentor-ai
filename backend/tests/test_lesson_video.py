"""Tests for video as part of the learning flow, and for serving it.

The rules under test:

  - /learn produces a video from the lesson it already generated
  - a video that fails to render does not take the lesson with it
  - adaptation renders a new video only when it produced new teaching
  - the only files reachable over HTTP are finished videos
  - no learner text ever reaches a filename

Almost nothing here encodes. The renderer is stubbed for flow tests, and
exactly one test writes a real MP4 through the whole path.

Run:  .venv/Scripts/python.exe tests/test_lesson_video.py
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient

import main
from app.models.learning import (
    AdaptationDecision,
    AnswerOption,
    Assessment,
    AssessmentQuestion,
    AssessmentResult,
    AssessmentSubmission,
    ConceptAnalysis,
    ConceptExplanation,
    LearningPlan,
    LessonElement,
    LessonScene,
    SubmittedAnswer,
    VisualLesson,
)
from app.models.video import VIDEO_FAILED_MESSAGE, LessonVideo
from app.orchestration import orchestrator
from app.services import assessment_store, lesson_video, video_storage
from app.services.learner_model import reset
from app.services.video_layout import VideoRenderConfig
from app.services.video_storage import (
    LocalVideoStorage,
    safe_video_slug,
    video_id_for,
)

captured: dict = {}

# Small enough to encode in about a second, for the one test that does.
TINY = VideoRenderConfig(
    width=320, height=180, fps=6,
    min_scene_seconds=0.2, max_scene_seconds=0.4,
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

def concept(name="Binary Search"):
    return ConceptAnalysis(
        concept=name, difficulty="beginner", prerequisites=["Arrays"],
        subtopics=["Halving"], learning_objective=f"Understand {name}.",
    )


def plan():
    return LearningPlan(steps=["one", "two"],
                        explanation_style="example-driven", estimated_steps=2)


def explanation():
    return ConceptExplanation(
        title="Binary Search",
        overview="A long enough overview to clear the validation floor here.",
        why_it_matters="Checking every element in turn is slow on large input.",
        key_idea="Comparing the middle element rules out one whole half.",
        how_it_works=["Look at the middle.", "Compare it.", "Repeat."],
        example="Searching for 7 in 2, 4, 7, 9 lands on 7 after two looks.",
        important_points=["It must be sorted.", "Halving gives log n."],
    )


def lesson(title="A Lesson"):
    return VisualLesson(
        title=title,
        introduction="What you are about to see.",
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


def question(text="Why?"):
    return AssessmentQuestion(
        question=text,
        options=[AnswerOption(id="A", text="right"),
                 AnswerOption(id="B", text="wrong")],
        correct_option_id="A", answer_explanation="Because.",
        type="conceptual", difficulty="beginner",
    )


def result(score=0.4, understanding="partial"):
    return AssessmentResult(score=score, understanding=understanding,
                            misconceptions=[], feedback="stub")


def decision(action="re_explain"):
    return AdaptationDecision(action=action, reason="stub",
                              target_misconception=None,
                              new_explanation_style=None, difficulty="beginner")


def temp_storage():
    """Point the application's storage at a fresh directory."""
    directory = Path(tempfile.mkdtemp(prefix="mentor-store-"))
    video_storage.use_storage(LocalVideoStorage(directory))
    return directory


def install_stubs(video=None, fail_video=False):
    """Stub every agent, and by default the renderer too."""
    captured.clear()
    assessment_store.reset()
    reset()

    def _video(built, learner_id=None):
        captured["video_calls"] = captured.get("video_calls", 0) + 1
        captured.setdefault("video_lessons", []).append(built)
        if fail_video:
            return LessonVideo(job_id=video_id_for(built), status="failed",
                               error=VIDEO_FAILED_MESSAGE)
        return video or LessonVideo(
            job_id=video_id_for(built), status="ready",
            video_url=f"/videos/{video_id_for(built)}.mp4",
            duration_seconds=4.0,
        )

    orchestrator.analyze_concept = lambda prompt: concept()
    orchestrator.create_concept_explanation = (
        lambda c, learner_context=None, concept_context=None: explanation()
    )
    orchestrator.create_learning_plan = (
        lambda c, learner_context=None, concept_context=None,
        raise_difficulty_to=None, reteach_misconception=None,
        avoid_explanation_style=None: plan()
    )
    orchestrator.create_visual_lesson = (
        lambda c, p, explanation_style=None, target_misconception=None,
        difficulty=None, adaptation_action=None:
        lesson(title=f"lesson for {adaptation_action}")
    )
    orchestrator.create_assessment = (
        lambda c, p, v, explanation=None, concept_context=None:
        Assessment(questions=[question(), question("How?")])
    )
    orchestrator.evaluate_assessment = (
        lambda c, review: captured.get("stub_result", result())
    )
    orchestrator.decide_adaptation = (
        lambda c, p, v, r, concept_context=None:
        captured.get("stub_decision", decision())
    )
    orchestrator.request_lesson_video = _video


def answer_all(session):
    return orchestrator.process_assessment_submission(
        "L001", session.concept, session.plan, session.visual_explanation,
        AssessmentSubmission(
            assessment_id=session.assessment.assessment_id,
            answers=[SubmittedAnswer(number=q.number, selected_option_id="A")
                     for q in session.assessment.questions],
        ),
    )


def rejects(call, exception, fragment):
    try:
        call()
    except exception as exc:
        assert fragment in str(exc), (fragment, str(exc))
    else:
        raise AssertionError(f"expected rejection: {fragment}")


# --------------------------------------------------------------------------
# /learn carries a video
# --------------------------------------------------------------------------

def test_learn_returns_a_video_for_the_lesson_it_generated():
    install_stubs()
    session = orchestrator.build_learning_session("L001", "Explain it")

    assert session.video is not None
    assert session.video.status == "ready"
    assert session.video.video_url.startswith("/videos/")


def test_the_video_is_made_from_the_session_s_own_lesson():
    """No second generation: the renderer gets the lesson already returned."""
    install_stubs()
    session = orchestrator.build_learning_session("L001", "Explain it")

    assert captured["video_calls"] == 1
    assert captured["video_lessons"][0] is session.visual_lesson


def test_everything_the_session_already_carried_is_still_there():
    install_stubs()
    session = orchestrator.build_learning_session("L001", "Explain it")

    for field in ("concept", "explanation", "plan", "visual_explanation",
                  "visual_lesson", "assessment", "learner_context"):
        assert getattr(session, field) is not None, field


def test_a_failed_video_leaves_the_lesson_intact():
    """§15 — the session must survive a rendering failure."""
    install_stubs(fail_video=True)
    session = orchestrator.build_learning_session("L001", "Explain it")

    assert session.video.status == "failed"
    assert session.video.video_url is None
    assert session.video.error == VIDEO_FAILED_MESSAGE

    # and the learner still has a whole lesson
    assert session.explanation.how_it_works
    assert session.visual_explanation.steps
    assert session.assessment.questions
    assert session.plan.steps


def test_a_failure_message_leaks_nothing():
    assert "Traceback" not in VIDEO_FAILED_MESSAGE
    assert "/" not in VIDEO_FAILED_MESSAGE
    assert "\\" not in VIDEO_FAILED_MESSAGE
    for secret in ("gemini", "api", "key", "ffmpeg", ".py"):
        assert secret not in VIDEO_FAILED_MESSAGE.lower()


# --------------------------------------------------------------------------
# adaptation renders only when it teaches
# --------------------------------------------------------------------------

def test_re_explaining_produces_a_new_video():
    install_stubs()
    session = orchestrator.build_learning_session("L001", "Explain it")
    captured["stub_result"] = result(0.2, "struggling")
    captured["stub_decision"] = decision("re_explain")
    outcome = answer_all(session)

    assert outcome.next_video is not None
    assert outcome.next_video.status == "ready"
    assert captured["video_calls"] == 2, "one for the lesson, one for the re-teach"


def test_increasing_difficulty_produces_a_new_video():
    install_stubs()
    session = orchestrator.build_learning_session("L001", "Explain it")
    captured["stub_result"] = result(0.9, "mastered")
    captured["stub_decision"] = decision("increase_difficulty")
    outcome = answer_all(session)

    assert outcome.next_video is not None
    assert captured["video_calls"] == 2


def test_the_new_video_is_of_the_new_lesson_not_the_old_one():
    install_stubs()
    session = orchestrator.build_learning_session("L001", "Explain it")
    captured["stub_result"] = result(0.2, "struggling")
    captured["stub_decision"] = decision("re_explain")
    outcome = answer_all(session)

    assert captured["video_lessons"][1] is outcome.next_visual_lesson
    assert outcome.next_video.job_id != session.video.job_id


def test_the_actions_that_teach_nothing_render_nothing():
    """Rendering a video nobody is shown is pure cost."""
    for action in ("move_to_next", "reassess"):
        install_stubs()
        session = orchestrator.build_learning_session("L001", "Explain it")
        captured["stub_result"] = result(0.9, "mastered")
        captured["stub_decision"] = decision(action)
        outcome = answer_all(session)

        assert outcome.next_video is None, action
        assert captured["video_calls"] == 1, action


# --------------------------------------------------------------------------
# identity and filenames
# --------------------------------------------------------------------------

def test_a_video_id_is_safe_for_a_filename():
    import re

    for title in ("Binary Search", "../../etc/passwd", "C:\\Windows\\evil",
                  "!!!", "", "a" * 500):
        identity = video_id_for(lesson(title=title))
        assert re.fullmatch(r"[a-z0-9][a-z0-9-]*", identity), identity
        assert ".." not in identity
        assert "/" not in identity and "\\" not in identity


def test_a_video_id_never_contains_learner_text():
    """The id comes from the agent's title and a digest, not from a prompt."""
    prompt = "please rm -rf my homework"
    identity = video_id_for(lesson(title="Binary Search"))
    assert "homework" not in identity
    assert safe_video_slug(prompt) not in identity


def test_the_same_lesson_always_gets_the_same_id():
    assert video_id_for(lesson()) == video_id_for(lesson())


def test_different_lessons_get_different_ids():
    assert video_id_for(lesson("One")) != video_id_for(lesson("Two"))

    changed = lesson()
    changed.scenes[0].caption = "Something else entirely."
    assert video_id_for(changed) != video_id_for(lesson()), (
        "the id must follow the content, not just the title"
    )


# --------------------------------------------------------------------------
# storage
# --------------------------------------------------------------------------

def test_publishing_moves_a_finished_file_into_storage():
    directory = temp_storage()
    try:
        store = video_storage.storage
        source = directory / "scratch.mp4"
        # A real container signature: publish now refuses anything that is
        # not plausibly an MP4, which is what stops a truncated render
        # being served as a finished one.
        source.write_bytes(b"\x00\x00\x00 ftypisom" + b"x" * 64)

        url = store.publish(source, "lesson-abc123")
        assert url == "/videos/lesson-abc123.mp4"
        assert not source.exists(), "the temporary file is moved, not copied"
        assert store.exists("lesson-abc123")
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_an_empty_or_missing_render_is_never_published():
    """§36 — a job is not ready while the file is still being written."""
    directory = temp_storage()
    try:
        store = video_storage.storage
        empty = directory / "empty.mp4"
        empty.write_bytes(b"")
        rejects(lambda: store.publish(empty, "lesson-empty"),
                ValueError, "missing or empty")

        rejects(lambda: store.publish(directory / "nope.mp4", "lesson-gone"),
                ValueError, "missing or empty")
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_an_unsafe_id_is_refused_by_storage():
    directory = temp_storage()
    try:
        store = video_storage.storage
        source = directory / "s.mp4"
        source.write_bytes(b"\x00\x00\x00 ftypisom" + b"x" * 64)
        for bad in ("../escape", "a/b", "a\\b", "C:evil", "", "-leading"):
            rejects(lambda b=bad: store.publish(source, b),
                    ValueError, "unsafe video id")
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_resolve_refuses_everything_that_is_not_a_finished_video():
    directory = temp_storage()
    try:
        store = video_storage.storage
        (directory / "real-abc.mp4").write_bytes(b"\x00\x00\x00 ftypisom")

        assert store.resolve("real-abc.mp4") is not None

        for hostile in (
            "../main.py", "../../.env", "..%2F..%2F.env",
            "real-abc.mp4/../../.env", "/etc/passwd", "C:\\Windows\\win.ini",
            "real-abc.txt", "real-abc", "missing.mp4", ".env", "",
        ):
            assert store.resolve(hostile) is None, hostile
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_resolve_stays_inside_its_own_directory():
    directory = temp_storage()
    try:
        outside = directory.parent / "secret.mp4"
        outside.write_bytes(b"should not be reachable")
        store = video_storage.storage
        assert store.resolve("../secret.mp4") is None
        outside.unlink()
    finally:
        shutil.rmtree(directory, ignore_errors=True)


# --------------------------------------------------------------------------
# HTTP serving
# --------------------------------------------------------------------------

def client():
    return TestClient(main.app)


def test_a_stored_video_is_served_with_the_right_type():
    directory = temp_storage()
    try:
        (directory / "lesson-served.mp4").write_bytes(b"\x00\x00\x00 ftypisom")
        response = client().get("/videos/lesson-served.mp4")

        assert response.status_code == 200
        assert response.headers["content-type"] == "video/mp4"
        assert b"ftyp" in response.content
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_traversal_attempts_get_a_plain_404():
    directory = temp_storage()
    try:
        web = client()
        for hostile in ("..%2F..%2Fmain.py", "..%2F.env", "not-there.mp4",
                        "lesson.txt"):
            response = web.get(f"/videos/{hostile}")
            assert response.status_code == 404, hostile
            body = response.text.lower()
            assert "traceback" not in body
            assert "c:\\" not in body and "/users/" not in body
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_backend_source_is_not_reachable():
    """No static mount means no route to anything but finished videos."""
    web = client()
    for path in ("/main.py", "/.env", "/app/config.py", "/backend/main.py",
                 "/static/main.py", "/generated_videos/../main.py"):
        assert web.get(path).status_code == 404, path


# --------------------------------------------------------------------------
# the one real encode
# --------------------------------------------------------------------------

def test_a_lesson_really_renders_publishes_and_serves():
    """End to end through the actual renderer, at a tiny size."""
    directory = temp_storage()
    try:
        built = lesson(title="Real Render Check")
        video = lesson_video.build_lesson_video(built, config=TINY)

        assert video.status == "ready", video.error
        assert video.video_url == f"/videos/{video_id_for(built)}.mp4"
        assert video.duration_seconds and video.duration_seconds > 0

        stored = directory / f"{video_id_for(built)}.mp4"
        assert stored.is_file() and stored.stat().st_size > 0
        assert b"ftyp" in stored.read_bytes()[:12]

        response = client().get(video.video_url)
        assert response.status_code == 200
        assert response.headers["content-type"] == "video/mp4"

        # no scratch directories left behind
        leftovers = list(directory.glob("mentor-render-*"))
        assert leftovers == [], leftovers
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_an_already_rendered_lesson_is_not_rendered_again():
    directory = temp_storage()
    try:
        built = lesson(title="Reuse Check")
        first = lesson_video.build_lesson_video(built, config=TINY)
        stored = directory / f"{video_id_for(built)}.mp4"
        stamp = stored.stat().st_mtime_ns

        second = lesson_video.build_lesson_video(built, config=TINY)

        assert second.status == "ready"
        assert second.video_url == first.video_url
        assert stored.stat().st_mtime_ns == stamp, "the file was re-encoded"
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_a_renderer_failure_becomes_a_failed_video_not_an_exception():
    directory = temp_storage()
    original = lesson_video.render_visual_lesson
    try:
        def _explode(*args, **kwargs):
            raise RuntimeError("ffmpeg died in C:\\secret\\path with KEY=abc123")

        lesson_video.render_visual_lesson = _explode
        video = lesson_video.build_lesson_video(lesson(), config=TINY)

        assert video.status == "failed"
        assert video.video_url is None
        assert video.error == VIDEO_FAILED_MESSAGE
        assert "secret" not in (video.error or "")
        assert "abc123" not in (video.error or "")
        assert list(directory.glob("*.mp4")) == [], "nothing was published"
    finally:
        lesson_video.render_visual_lesson = original
        shutil.rmtree(directory, ignore_errors=True)


def test_rendering_never_calls_gemini():
    """The guard is installed; a render must not trip it."""
    from no_database import install as close_database
    from no_gemini import install as close_gemini

    close_gemini()
    close_database()
    directory = temp_storage()
    try:
        video = lesson_video.build_lesson_video(
            lesson(title="Guarded Render"), config=TINY
        )
        assert video.status == "ready", video.error
    finally:
        shutil.rmtree(directory, ignore_errors=True)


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
