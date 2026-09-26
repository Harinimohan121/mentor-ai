"""Phase 8: deterministic evaluation checks and workflow observability.

What is being tested is the evaluator itself — that it notices what it
claims to notice, and stays quiet about what it cannot know. A validator
nobody has tried to fool is not evidence of anything.

Two things this file deliberately does NOT assert:

  That a lesson is pedagogically good. No check here could establish
  that, and the evaluator does not claim to.

  That a number between 0 and 100 means anything. There is no score.

No Gemini, no speech engine, no network.

Run:  .venv/Scripts/python.exe tests/test_evaluation.py
"""

import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient

import main
from app.config import settings
from app.models.learning import (
    AdaptationDecision,
    AdaptationOutcome,
    AdaptationTrace,
    AnswerOption,
    Assessment,
    AssessmentQuestion,
    AssessmentResult,
    AssessmentReview,
    ConceptAnalysis,
    LessonElement,
    LessonScene,
    NextLessonState,
    QuestionOutcome,
    VisualLesson,
)
from app.models.learner import LearnerProfile, LearningHistory
from app.models.video import VIDEO_FAILED_MESSAGE, LessonVideo
from app.services import evaluation, lesson_video, observability, video_storage
from app.services.evaluation import (
    evaluate_adaptation,
    evaluate_assessment_alignment,
    evaluate_lesson_video,
    evaluate_visual_lesson,
    evaluate_video_file,
)
from app.services.observability import Timings, correlate, event
from app.services.video_layout import VideoRenderConfig
from app.services.video_storage import LocalVideoStorage, video_id_for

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
# deterministic fixtures — three concepts, no model involved
# --------------------------------------------------------------------------

def binary_search_lesson() -> VisualLesson:
    cells = lambda states: [  # noqa: E731
        LessonElement(id=f"array_{i}", kind="array", value=str(v), state=s)
        for i, (v, s) in enumerate(zip([2, 5, 8, 12], states))
    ]
    return VisualLesson(
        title="Binary Search",
        introduction="Watch the search space halve at every comparison.",
        scenes=[
            LessonScene(scene_id="setup", purpose="setup",
                        elements=cells(["default"] * 4),
                        caption="A sorted array.",
                        narration="Four values, already in order."),
            LessonScene(scene_id="probe", purpose="step", emphasis="key",
                        elements=cells(["default", "highlighted", "default",
                                        "default"])
                        + [LessonElement(id="mid", kind="pointer", value="mid",
                                         target_id="array_1")],
                        caption="Check the middle.",
                        narration="We compare the target with the middle value."),
            LessonScene(scene_id="result", purpose="result",
                        elements=cells(["muted", "muted", "active", "default"]),
                        caption="The left half is gone.",
                        narration="Everything smaller is set aside at once."),
        ],
    )


def heap_lesson() -> VisualLesson:
    return VisualLesson(
        title="Binary Heap",
        introduction="How a heap keeps its largest value at the top.",
        scenes=[
            LessonScene(scene_id="tree", purpose="setup",
                        elements=[
                            LessonElement(id="root", kind="node", value="42"),
                            LessonElement(id="left", kind="node", value="17",
                                          target_id="root"),
                        ],
                        caption="A heap is a tree.",
                        narration="Each parent is at least as large as its children."),
            LessonScene(scene_id="push", purpose="step",
                        elements=[
                            LessonElement(id="root", kind="node", value="42"),
                            LessonElement(id="left", kind="node", value="17",
                                          state="highlighted", target_id="root"),
                            LessonElement(id="s1", kind="stack", value="push 50"),
                        ],
                        caption="A new value arrives.",
                        narration="It is added at the bottom and moves up."),
            LessonScene(scene_id="recap", purpose="recap",
                        elements=[
                            LessonElement(id="root", kind="node", value="50",
                                          state="active"),
                            LessonElement(id="left", kind="node", value="17",
                                          target_id="root"),
                        ],
                        caption="The largest is back on top.",
                        narration="The heap property is restored."),
        ],
    )


def array_traversal_lesson() -> VisualLesson:
    return VisualLesson(
        title="Array Traversal",
        introduction="Visiting every element exactly once.",
        scenes=[
            LessonScene(scene_id="start", purpose="setup",
                        elements=[
                            LessonElement(id=f"c{i}", kind="array", value=str(i))
                            for i in range(4)
                        ] + [LessonElement(id="note", kind="text",
                                           value="We will visit each in turn.")],
                        caption="Four elements.",
                        narration="An array of four values to walk through."),
            LessonScene(scene_id="walk", purpose="step",
                        elements=[
                            LessonElement(
                                id=f"c{i}", kind="array", value=str(i),
                                state="active" if i == 1 else "default")
                            for i in range(4)
                        ],
                        caption="Visit the second.",
                        narration="The index moves one step to the right."),
        ],
    )


FIXTURES = {
    "binary_search": binary_search_lesson,
    "heap": heap_lesson,
    "array_traversal": array_traversal_lesson,
}


def concept(name="Binary Search"):
    return ConceptAnalysis(
        concept=name, difficulty="beginner", prerequisites=["Arrays"],
        subtopics=["Halving"], learning_objective=f"Understand {name}.")


def learner_assessment(types=("conceptual", "application")):
    questions = [
        AssessmentQuestion(
            question=f"Question {n}?",
            options=[AnswerOption(id="A", text="right"),
                     AnswerOption(id="B", text="wrong")],
            correct_option_id="A", answer_explanation="Because.",
            type=kind, difficulty="beginner")
        for n, kind in enumerate(types, 1)
    ]
    return Assessment(questions=questions).for_learner("handle")


# Distinguishes "the caller did not say" from "the caller said None",
# which matters because an outcome claiming to have generated a lesson
# while carrying none is exactly the inconsistency being tested for.
_UNSET = object()


def outcome(
    action="re_explain", status="generated", understanding="struggling",
    next_lesson=_UNSET, trace=None,
):
    if next_lesson is _UNSET:
        lesson = binary_search_lesson() if status == "generated" else None
    else:
        lesson = next_lesson
    return AdaptationOutcome(
        review=AssessmentReview(
            correct_count=1, total_questions=2,
            outcomes=[
                QuestionOutcome(
                    number=n, question=f"Q{n}",
                    options=[AnswerOption(id="A", text="a"),
                             AnswerOption(id="B", text="b")],
                    selected_option_id="A" if n == 1 else "B",
                    correct_option_id="A", is_correct=n == 1,
                    answer_explanation="Because.")
                for n in (1, 2)
            ]),
        result=AssessmentResult(score=0.5, understanding=understanding,
                                misconceptions=[], feedback="ok"),
        decision=AdaptationDecision(
            action=action, reason="a stated reason",
            target_misconception=None, new_explanation_style=None,
            difficulty="beginner"),
        learner=LearnerProfile(
            learner_id="L001",
            learning_history=[LearningHistory(
                concept_id="binary_search", concept="Binary Search",
                score=0.5, mastery_after_attempt=0.5,
                understanding=understanding, adaptation_action=action)]),
        next_visual_lesson=lesson,
        next_visual_explanation=lesson.for_frames() if lesson else None,
        next_lesson=NextLessonState(
            status=status,
            reason="could not be prepared" if status == "unavailable" else None),
        trace=trace,
    )


def temp_storage():
    directory = Path(tempfile.mkdtemp(prefix="mentor-eval-"))
    video_storage.use_storage(LocalVideoStorage(directory))
    return directory


def failed(report, name):
    return any(c.name == name and c.severity == "fail" for c in report.checks)


def warned(report, name):
    return any(c.name == name and c.severity == "warn" for c in report.checks)


# --------------------------------------------------------------------------
# lesson checks
# --------------------------------------------------------------------------

def test_every_fixture_passes_every_lesson_check():
    for name, build in FIXTURES.items():
        report = evaluate_visual_lesson(build())
        assert report.passed, f"{name}: {[c.name for c in report.failures]}"


def test_a_report_names_what_it_checked():
    report = evaluate_visual_lesson(binary_search_lesson())
    names = {c.name for c in report.checks}
    for expected in ("title_present", "introduction_present", "contract_valid",
                     "all_primitives_supported", "renderable",
                     "every_scene_narrated"):
        assert expected in names, expected


def test_a_report_carries_no_quality_score():
    """§24 — transparent evidence, not an invented number out of 100."""
    report = evaluate_visual_lesson(binary_search_lesson())
    assert not hasattr(report, "score")
    assert not hasattr(report, "quality")
    for key in report.metrics:
        assert "score" not in key.lower(), key
        assert "quality" not in key.lower(), key


def test_a_broken_reference_fails_the_contract_check():
    broken = binary_search_lesson()
    broken.scenes[1].elements[-1].target_id = "nowhere"
    report = evaluate_visual_lesson(broken)
    assert not report.passed
    assert failed(report, "contract_valid")


def test_a_blank_title_fails():
    thin = binary_search_lesson().model_copy(update={"title": "  "})
    assert failed(evaluate_visual_lesson(thin), "title_present")


def test_an_unsupported_primitive_fails():
    lesson = binary_search_lesson()
    lesson.scenes[0].elements.append(
        LessonElement.model_construct(id="x", kind="hologram", value="v",
                                      state="default", parent_id=None,
                                      target_id=None))
    report = evaluate_visual_lesson(lesson)
    assert not report.passed
    assert failed(report, "all_primitives_supported")
    assert failed(report, "renderable")


def test_a_thin_lesson_warns_rather_than_fails():
    """A two-scene lesson is valid but worth a look. Warnings do not fail."""
    thin = binary_search_lesson()
    thin.scenes = thin.scenes[:2]
    report = evaluate_visual_lesson(thin)
    assert report.passed, "a thin lesson is not a broken one"
    assert warned(report, "enough_scenes_to_develop_an_idea")


def test_a_caption_that_repeats_the_narration_warns():
    lesson = binary_search_lesson()
    for scene in lesson.scenes:
        scene.caption = scene.narration
    report = evaluate_visual_lesson(lesson)
    assert report.passed
    assert warned(report, "caption_and_narration_differ")


def test_an_overlong_caption_warns():
    lesson = binary_search_lesson()
    lesson.scenes[0].caption = "word " * 40
    assert warned(evaluate_visual_lesson(lesson), "captions_short_enough_to_read")


def test_the_report_counts_what_is_actually_there():
    report = evaluate_visual_lesson(binary_search_lesson())
    assert report.metrics["scenes"] == 3
    assert report.metrics["distinct_element_ids"] == 5  # 4 cells + the pointer
    assert "array" in report.metrics["kinds_used"]


def test_evaluation_is_deterministic():
    first = evaluate_visual_lesson(heap_lesson())
    second = evaluate_visual_lesson(heap_lesson())
    assert [(c.name, c.severity) for c in first.checks] == [
        (c.name, c.severity) for c in second.checks
    ]
    assert first.metrics == second.metrics


def test_evaluation_calls_no_model():
    import ast

    source = Path(evaluation.__file__).read_text(encoding="utf-8")
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
    assert not any("gemini" in n or "genai" in n for n in imported), imported


# --------------------------------------------------------------------------
# video checks
# --------------------------------------------------------------------------

def test_a_real_render_passes_the_video_checks():
    directory = temp_storage()
    try:
        built = array_traversal_lesson()
        video = lesson_video.build_lesson_video(built, config=TINY)
        assert video.status == "ready", video.error

        path = directory / f"{video_id_for(built)}.mp4"
        report = evaluate_video_file(path, config=TINY, expect_audio=False)

        assert report.passed, [c.name for c in report.failures]
        assert report.metrics["bytes"] > 0
        assert "duration" in report.metrics
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_a_missing_file_fails_immediately():
    report = evaluate_video_file(Path("no-such-file.mp4"), config=TINY)
    assert not report.passed
    assert failed(report, "file_exists")


def test_a_file_that_is_not_a_video_fails():
    place = Path(tempfile.mkdtemp())
    try:
        fake = place / "fake.mp4"
        fake.write_bytes(b"this is definitely not a container")
        report = evaluate_video_file(fake, config=TINY)
        assert not report.passed
        assert failed(report, "mp4_container")
    finally:
        shutil.rmtree(place, ignore_errors=True)


def test_the_wrong_resolution_fails():
    directory = temp_storage()
    try:
        built = array_traversal_lesson()
        lesson_video.build_lesson_video(built, config=TINY)
        path = directory / f"{video_id_for(built)}.mp4"

        # Checked against a config it was not rendered with.
        report = evaluate_video_file(path, config=VideoRenderConfig())
        assert failed(report, "expected_resolution")
    finally:
        shutil.rmtree(directory, ignore_errors=True)


# --------------------------------------------------------------------------
# job consistency
# --------------------------------------------------------------------------

def test_a_ready_job_must_have_its_artifact():
    directory = temp_storage()
    try:
        claim = LessonVideo(job_id="lesson-missing", status="ready",
                            video_url="/videos/lesson-missing.mp4")
        report = evaluate_lesson_video(claim)
        assert not report.passed
        assert failed(report, "ready_artifact_exists")
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_a_failed_job_must_have_published_nothing():
    directory = temp_storage()
    try:
        (directory / "lesson-leaky.mp4").write_bytes(
            b"\x00\x00\x00 ftypisom" + b"x" * 40)
        claim = LessonVideo(job_id="lesson-leaky", status="failed",
                            error=VIDEO_FAILED_MESSAGE)
        report = evaluate_lesson_video(claim)
        assert not report.passed
        assert failed(report, "failed_published_nothing")
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_a_consistent_job_passes():
    directory = temp_storage()
    try:
        (directory / "lesson-good.mp4").write_bytes(
            b"\x00\x00\x00 ftypisom" + b"x" * 40)
        ready = LessonVideo(job_id="lesson-good", status="ready",
                            video_url="/videos/lesson-good.mp4")
        assert evaluate_lesson_video(ready).passed

        gone = LessonVideo(job_id="lesson-absent", status="failed",
                           error=VIDEO_FAILED_MESSAGE)
        assert evaluate_lesson_video(gone).passed
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_a_pending_job_must_not_advertise_a_url():
    claim = LessonVideo(job_id="j", status="rendering",
                        video_url="/videos/j.mp4")
    assert failed(evaluate_lesson_video(claim), "pending_has_no_url")


# --------------------------------------------------------------------------
# adaptation traces
# --------------------------------------------------------------------------

def test_a_coherent_adaptation_passes():
    assert evaluate_adaptation(outcome()).passed


def test_a_teaching_action_with_no_lesson_is_caught():
    broken = outcome(action="re_explain", status="generated", next_lesson=None)
    report = evaluate_adaptation(broken)
    assert not report.passed
    assert failed(report, "teaching_action_produced_a_lesson")


def test_an_unavailable_next_lesson_warns_but_does_not_fail():
    """§3 — the committed result still stands, so this is not a defect."""
    report = evaluate_adaptation(outcome(status="unavailable"))
    assert report.passed
    assert warned(report, "next_lesson_unavailable")
    assert not failed(report, "failure_is_stated_not_hidden")


def test_a_non_teaching_action_that_rendered_something_is_caught():
    broken = outcome(action="move_to_next", status="not_required",
                     understanding="mastered",
                     next_lesson=binary_search_lesson())
    report = evaluate_adaptation(broken)
    assert not report.passed
    assert failed(report, "non_teaching_action_rendered_nothing")


def test_advancing_a_struggling_learner_is_caught():
    broken = outcome(action="increase_difficulty", understanding="struggling")
    report = evaluate_adaptation(broken)
    assert not report.passed
    assert failed(report, "struggling_learner_not_advanced")


def test_a_trace_that_contradicts_its_outcome_is_caught():
    mismatched = outcome(
        trace=AdaptationTrace(action="move_to_next", next_lesson_title=None))
    report = evaluate_adaptation(mismatched)
    assert not report.passed
    assert failed(report, "trace_matches_action")


def test_re_teaching_the_same_way_warns():
    same = outcome(trace=AdaptationTrace(
        action="re_explain", next_lesson_title="Binary Search",
        previous_explanation_style="diagram-driven",
        next_explanation_style="diagram-driven"))
    report = evaluate_adaptation(same)
    assert warned(report, "re_explanation_changed_strategy")


# --------------------------------------------------------------------------
# assessment alignment
# --------------------------------------------------------------------------

def test_a_reasonable_assessment_passes():
    assert evaluate_assessment_alignment(
        concept(), learner_assessment()).passed


def test_an_assessment_of_only_definitions_warns():
    report = evaluate_assessment_alignment(
        concept(), learner_assessment(("recall", "recall")))
    assert report.passed
    assert warned(report, "not_mostly_recall")
    assert warned(report, "more_than_one_kind_of_question")


def test_the_alignment_check_confirms_no_key_leaked():
    report = evaluate_assessment_alignment(concept(), learner_assessment())
    assert not failed(report, "no_answer_key_leaked")


# --------------------------------------------------------------------------
# observability
# --------------------------------------------------------------------------

class Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record):
        self.records.append(record)


def capture_events():
    handler = Capture()
    logger = logging.getLogger("mentor.events")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    return logger, handler


def test_an_event_carries_its_name_and_fields():
    logger, handler = capture_events()
    try:
        event(observability.CONCEPT_ANALYZED, concept_id="binary_search")
        assert handler.records
        record = handler.records[-1]
        assert record.event == observability.CONCEPT_ANALYZED
        assert record.fields["concept_id"] == "binary_search"
    finally:
        logger.removeHandler(handler)


def test_sensitive_fields_are_dropped_not_redacted():
    """§26 — a field that should not be logged should not be half-logged."""
    logger, handler = capture_events()
    try:
        event(
            observability.LESSON_GENERATED,
            concept_id="binary_search",
            api_key="sk-secret", prompt="the whole prompt",
            narration="the spoken line", path="C:\\Users\\someone\\x.mp4",
            answers=["A", "B"],
        )
        fields = handler.records[-1].fields
        assert fields["concept_id"] == "binary_search"
        for banned in ("api_key", "prompt", "narration", "path", "answers"):
            assert banned not in fields, banned

        rendered = handler.records[-1].getMessage()
        for secret in ("sk-secret", "the whole prompt", "C:\\Users"):
            assert secret not in rendered, secret
    finally:
        logger.removeHandler(handler)


def test_a_correlation_id_ties_events_together():
    logger, handler = capture_events()
    try:
        with correlate() as correlation_id:
            event(observability.LEARNING_REQUEST_STARTED, learner_id="L001")
            event(observability.VIDEO_JOB_CREATED, job_id="j")

        ids = {r.fields.get("correlation_id") for r in handler.records[-2:]}
        assert ids == {correlation_id}
        assert len(correlation_id) == 12
    finally:
        logger.removeHandler(handler)


def test_correlation_does_not_leak_between_workflows():
    logger, handler = capture_events()
    try:
        with correlate() as first:
            event(observability.LEARNING_REQUEST_STARTED, learner_id="L001")
        with correlate() as second:
            event(observability.LEARNING_REQUEST_STARTED, learner_id="L002")

        assert first != second
        assert handler.records[-2].fields["correlation_id"] == first
        assert handler.records[-1].fields["correlation_id"] == second
    finally:
        logger.removeHandler(handler)


def test_events_outside_a_workflow_carry_no_id():
    logger, handler = capture_events()
    try:
        event(observability.VIDEO_JOB_READY, job_id="j")
        assert "correlation_id" not in handler.records[-1].fields
    finally:
        logger.removeHandler(handler)


def test_events_actually_reach_a_handler_when_the_app_runs():
    """Emitted-and-dropped is the failure mode this guards against.

    A library logger with no handler writes into nothing. The tests here
    attach their own, so they would pass while the running application
    logged absolutely nothing — which is exactly what happened before
    configure_logging existed.
    """
    import main  # importing the app configures it

    mentor = logging.getLogger("mentor")
    assert mentor.handlers, "no handler on the mentor logger"
    assert mentor.level <= logging.INFO
    assert not mentor.propagate, "events would be printed twice"

    # and configuring twice does not stack handlers
    before = len(mentor.handlers)
    observability.configure_logging()
    assert len(mentor.handlers) == before


def test_timings_measure_stages_separately():
    timings = Timings()
    with timings.measure("first"):
        pass
    with timings.measure("second"):
        pass

    assert set(timings.stages) == {"first", "second"}
    assert all(v >= 0 for v in timings.stages.values())
    assert timings.total_seconds == round(sum(timings.stages.values()), 3)
    assert set(timings.as_fields()) == {"first_seconds", "second_seconds"}


def test_timings_are_recorded_even_when_a_stage_raises():
    timings = Timings()
    try:
        with timings.measure("doomed"):
            raise RuntimeError("boom")
    except RuntimeError:
        pass
    assert "doomed" in timings.stages


def test_the_correlation_id_never_reaches_the_renderer():
    """§27 — an id that changes per request must not change the video."""
    import ast

    from app.services import video_layout, video_renderer

    for module in (video_layout, video_renderer):
        source = Path(module.__file__).read_text(encoding="utf-8")
        imported = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
            elif isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)
        assert not any("observability" in n for n in imported), module.__name__


def test_two_renders_of_one_lesson_stay_byte_identical_under_correlation():
    """Observability must not perturb deterministic output."""
    directory = temp_storage()
    try:
        built = array_traversal_lesson()
        with correlate("aaaaaaaaaaaa"):
            first = lesson_video.build_lesson_video(built, config=TINY)
        first_bytes = (directory / f"{video_id_for(built)}.mp4").read_bytes()

        (directory / f"{video_id_for(built)}.mp4").unlink()
        with correlate("bbbbbbbbbbbb"):
            second = lesson_video.build_lesson_video(built, config=TINY)
        second_bytes = (directory / f"{video_id_for(built)}.mp4").read_bytes()

        assert first.status == second.status == "ready"
        assert first_bytes == second_bytes
    finally:
        shutil.rmtree(directory, ignore_errors=True)


# --------------------------------------------------------------------------
# the evaluation endpoint
# --------------------------------------------------------------------------

def test_the_endpoint_reports_a_good_lesson():
    from authenticated import sign_in

    response = sign_in().post(
        "/evaluation/lesson", json=binary_search_lesson().model_dump())
    assert response.status_code == 200
    body = response.json()
    assert body["passed"] is True
    assert body["metrics"]["scenes"] == 3
    assert any(c["name"] == "renderable" for c in body["checks"])


def test_the_endpoint_reports_a_broken_lesson():
    broken = binary_search_lesson()
    broken.scenes[1].elements[-1].target_id = "nowhere"
    from authenticated import sign_in

    body = sign_in().post(
        "/evaluation/lesson", json=broken.model_dump()).json()
    assert body["passed"] is False
    assert any(c["name"] == "contract_valid" and c["severity"] == "fail"
               for c in body["checks"])


def test_the_endpoint_touches_no_learner_data():
    import ast

    source = Path(main.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "evaluate_lesson":
            code = ast.unparse(node)
            for banned in ("learner_id", "learner_model", "build_learner"):
                assert banned not in code, banned
            break
    else:
        raise AssertionError("the evaluation route was not found")


def test_a_request_is_tagged_with_a_correlation_id():
    response = TestClient(main.app).get("/")
    assert len(response.headers.get("X-Correlation-Id", "")) == 12


def test_the_correlation_id_is_readable_by_the_browser():
    """Sending the header is not the same as letting a client see it.

    A browser only exposes the safelisted response headers to a
    cross-origin caller; anything else has to be named in
    Access-Control-Expose-Headers or reads back as null. The id was
    being sent and silently discarded by every client it was for, which
    is a header that exists only in curl.
    """
    origin = settings.cors_origins[0]
    response = TestClient(main.app).get("/", headers={"Origin": origin})

    exposed = response.headers.get("Access-Control-Expose-Headers", "")
    names = {name.strip().lower() for name in exposed.split(",")}
    assert "x-correlation-id" in names, exposed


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
