"""Phase 6 + 7: failure consistency, idempotency, and evidence-driven adaptation.

The rules under test:

  - a submission that is marked and committed never comes back as a 500
  - the same submission twice is one attempt, not two
  - a job cannot reach a state it has no legal route to
  - a render that fails leaves nothing published
  - narration that fails still produces a usable lesson
  - the next lesson is planned from the evidence of the attempt that
    caused it, not from the plan that preceded it

No Gemini, no speech engine, no network.

Run:  .venv/Scripts/python.exe tests/test_reliability.py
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
    NEXT_LESSON_UNAVAILABLE,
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
from app.services import (
    assessment_store,
    learner_model,
    lesson_video,
    tts,
    video_jobs,
    video_storage,
)
from app.services.learner_model import reset
from app.services.video_jobs import (
    IllegalJobTransition,
    InlineVideoJobs,
    VideoJobs,
    can_transition,
)
from app.services.video_layout import VideoRenderConfig
from app.services.video_storage import LocalVideoStorage, video_id_for

captured: dict = {}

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

SORTEDNESS = "Thinks binary search works on unsorted data"


# --------------------------------------------------------------------------
# fixtures
# --------------------------------------------------------------------------

def concept(name="Binary Search"):
    return ConceptAnalysis(
        concept=name, difficulty="beginner", prerequisites=["Arrays"],
        subtopics=["Halving"], learning_objective=f"Understand {name}.",
    )


def plan(style="diagram-driven"):
    return LearningPlan(steps=["one", "two"], explanation_style=style,
                        estimated_steps=2)


def explanation():
    return ConceptExplanation(
        title="Binary Search",
        overview="A long enough overview to clear the validation floor here.",
        why_it_matters="Checking every element in turn is slow on large input.",
        key_idea="Comparing the middle element rules out one whole half.",
        how_it_works=["Look.", "Compare.", "Repeat."],
        example="Searching for 7 in 2, 4, 7, 9 lands on 7 after two looks.",
        important_points=["It must be sorted.", "Halving gives log n."],
    )


def lesson(title="A Lesson"):
    return VisualLesson(
        title=title, introduction="What you are about to see.",
        scenes=[
            LessonScene(
                scene_id="one", purpose="setup",
                elements=[LessonElement(id="c1", kind="array", value="4")],
                caption="First.", narration="The first narration."),
            LessonScene(
                scene_id="two", purpose="step",
                elements=[LessonElement(id="c1", kind="array", value="4",
                                        state="highlighted")],
                caption="Second.", narration="The second narration."),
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


def result(score=0.2, understanding="struggling", misconceptions=(SORTEDNESS,)):
    return AssessmentResult(
        score=score, understanding=understanding,
        misconceptions=list(misconceptions), feedback="stub feedback")


def decision(action="re_explain", target=SORTEDNESS, style="contrast-driven"):
    return AdaptationDecision(
        action=action, reason="stub", target_misconception=target,
        new_explanation_style=style, difficulty="beginner")


def temp_storage():
    directory = Path(tempfile.mkdtemp(prefix="mentor-rel-"))
    video_storage.use_storage(LocalVideoStorage(directory))
    return directory


def install_stubs(plan_fails=False, lesson_fails=False):
    """Stub the agents; optionally make the next-teaching step fail."""
    captured.clear()
    assessment_store.reset()
    reset()

    def _plan(c, learner_context=None, concept_context=None,
              raise_difficulty_to=None, reteach_misconception=None,
              avoid_explanation_style=None):
        captured["plan_calls"] = captured.get("plan_calls", 0) + 1
        captured["plan_learner_context"] = learner_context
        captured["plan_concept_context"] = concept_context
        captured["plan_raise_to"] = raise_difficulty_to
        captured["plan_reteach"] = reteach_misconception
        captured["plan_avoid"] = avoid_explanation_style
        if plan_fails and captured["plan_calls"] > 1:
            raise RuntimeError("Gemini said no: KEY=sk-secret at C:\\x\\y.py")
        return plan(style=f"style-{captured['plan_calls']}")

    def _lesson(c, p, explanation_style=None, target_misconception=None,
                difficulty=None, adaptation_action=None):
        captured["lesson_calls"] = captured.get("lesson_calls", 0) + 1
        captured["lesson_plan"] = p
        captured["lesson_target"] = target_misconception
        captured["lesson_action"] = adaptation_action
        if lesson_fails and adaptation_action is not None:
            raise RuntimeError("visual generation exploded")
        return lesson(title=f"lesson for {adaptation_action}")

    def _video(built, learner_id=None):
        captured["video_calls"] = captured.get("video_calls", 0) + 1
        return LessonVideo(job_id=video_id_for(built), status="ready",
                           video_url=f"/videos/{video_id_for(built)}.mp4")

    orchestrator.analyze_concept = lambda prompt: concept()
    orchestrator.create_concept_explanation = (
        lambda c, learner_context=None, concept_context=None: explanation())
    orchestrator.create_learning_plan = _plan
    orchestrator.create_visual_lesson = _lesson
    orchestrator.create_assessment = (
        lambda c, p, v, explanation=None, concept_context=None:
        Assessment(questions=[question(), question("How?")]))
    orchestrator.evaluate_assessment = (
        lambda c, review: captured.get("stub_result", result()))
    orchestrator.decide_adaptation = (
        lambda c, p, v, r, concept_context=None:
        captured.get("stub_decision", decision()))
    orchestrator.request_lesson_video = _video


def start():
    return orchestrator.build_learning_session("L001", "Explain it")


def submit(session, learner_id="L001"):
    return orchestrator.process_assessment_submission(
        learner_id, session.concept, session.plan, session.visual_explanation,
        AssessmentSubmission(
            assessment_id=session.assessment.assessment_id,
            answers=[SubmittedAnswer(number=q.number, selected_option_id="A")
                     for q in session.assessment.questions]))


def progress_of(learner_id="L001", concept_id="binary_search"):
    return learner_model.get_or_create_learner(learner_id).concept_progress.get(
        concept_id)


def rejects(call, exception, fragment):
    try:
        call()
    except exception as exc:
        assert fragment in str(exc), (fragment, str(exc))
    else:
        raise AssertionError(f"expected rejection: {fragment}")


# --------------------------------------------------------------------------
# PHASE 6 — failure consistency
# --------------------------------------------------------------------------

def test_a_committed_attempt_is_never_reported_as_a_failure():
    """The bug this phase exists for: state written, then a 500."""
    install_stubs(plan_fails=True)
    session = start()

    outcome = submit(session)  # must not raise

    assert outcome.result.understanding == "struggling"
    assert outcome.review.total_questions == 2
    assert outcome.next_lesson.status == "unavailable"
    assert outcome.next_lesson.reason == NEXT_LESSON_UNAVAILABLE
    assert outcome.next_visual_lesson is None
    assert outcome.next_video is None
    # and the evidence really was committed
    assert progress_of().attempts == 1


def test_a_failed_next_lesson_leaks_nothing():
    install_stubs(plan_fails=True)
    outcome = submit(start())
    rendered = outcome.model_dump_json()
    for secret in ("sk-secret", "C:\\", "Traceback", ".py", "Gemini"):
        assert secret not in rendered, secret


def test_a_failing_visual_agent_is_contained_the_same_way():
    install_stubs(lesson_fails=True)
    outcome = submit(start())

    assert outcome.next_lesson.status == "unavailable"
    assert outcome.result is not None
    assert progress_of().attempts == 1


def test_a_successful_adaptation_says_so_explicitly():
    install_stubs()
    outcome = submit(start())

    assert outcome.next_lesson.status == "generated"
    assert outcome.next_lesson.reason is None
    assert outcome.next_visual_lesson is not None


def test_an_action_that_teaches_nothing_is_not_a_failure():
    """'not_required' and 'unavailable' must not look the same."""
    install_stubs()
    captured["stub_result"] = result(0.9, "mastered", ())
    captured["stub_decision"] = decision("move_to_next", target=None)
    outcome = submit(start())

    assert outcome.next_lesson.status == "not_required"
    assert outcome.next_lesson.reason is None
    assert outcome.next_visual_lesson is None


# --------------------------------------------------------------------------
# PHASE 6 — idempotency
# --------------------------------------------------------------------------

def test_the_same_submission_twice_is_one_attempt():
    """§4 — a retry must not mark the sitting again."""
    install_stubs()
    session = start()

    first = submit(session)
    assert progress_of().attempts == 1
    mastery = progress_of().mastery_score

    second = submit(session)

    assert progress_of().attempts == 1, "the attempt was counted twice"
    assert progress_of().mastery_score == mastery, "mastery moved twice"
    assert second.result.score == first.result.score
    assert second.review.model_dump() == first.review.model_dump()


def test_a_retry_after_a_failed_next_lesson_still_does_not_double_count():
    """The exact sequence that motivated this: commit, fail, retry."""
    install_stubs(plan_fails=True)
    session = start()

    first = submit(session)
    assert first.next_lesson.status == "unavailable"
    assert progress_of().attempts == 1

    second = submit(session)

    assert progress_of().attempts == 1
    assert second.next_lesson.status == "unavailable"


def test_a_repeat_submission_runs_no_agents_at_all():
    install_stubs()
    session = start()
    submit(session)
    before = dict(captured)

    submit(session)

    assert captured["plan_calls"] == before["plan_calls"]
    assert captured["lesson_calls"] == before["lesson_calls"]
    assert captured.get("video_calls") == before.get("video_calls")


def test_two_different_sittings_are_two_attempts():
    """Idempotency is per assessment, not per learner."""
    install_stubs()
    submit(start())
    submit(start())
    assert progress_of().attempts == 2


def test_another_learners_handle_is_still_refused():
    """The ownership check is not weakened by the replay path.

    The replay shortcut returns None for a handle that is not this
    learner's, so the request falls through to the ownership check
    rather than round it — and the refusal says nothing about whether
    the handle exists, because identity is now a security boundary
    rather than a wiring check.
    """
    from app.services.assessment_store import UnknownAssessment

    install_stubs()
    session = start()
    rejects(lambda: submit(session, learner_id="L999"),
            UnknownAssessment, "no longer available")


# --------------------------------------------------------------------------
# PHASE 6 — job state machine
# --------------------------------------------------------------------------

def test_the_legal_transitions_are_exactly_these():
    assert can_transition(None, "queued")
    assert can_transition(None, "ready")
    assert not can_transition(None, "rendering")

    assert can_transition("queued", "rendering")
    assert can_transition("queued", "failed")
    assert not can_transition("queued", "ready")

    assert can_transition("rendering", "ready")
    assert can_transition("rendering", "failed")
    assert not can_transition("rendering", "queued")

    # a finished video does not un-finish
    for target in ("queued", "rendering", "failed", "ready"):
        assert not can_transition("ready", target), target

    # a failed job may be retried, and nothing else
    assert can_transition("failed", "queued")
    assert not can_transition("failed", "ready")
    assert not can_transition("failed", "rendering")


def test_an_illegal_transition_is_refused_at_runtime():
    runner = VideoJobs()
    runner._jobs["j"] = LessonVideo(job_id="j", status="ready",
                                    video_url="/videos/j.mp4")
    rejects(
        lambda: runner._set("j", LessonVideo(job_id="j", status="rendering")),
        IllegalJobTransition, "cannot move from",
    )


def test_ready_without_a_url_is_refused():
    """A READY job that cannot be played is worse than a failed one."""
    runner = VideoJobs()
    runner._jobs["j"] = LessonVideo(job_id="j", status="rendering")
    rejects(
        lambda: runner._set("j", LessonVideo(job_id="j", status="ready")),
        IllegalJobTransition, "without a video_url",
    )


def test_a_real_job_walks_the_state_machine():
    directory = temp_storage()
    runner = video_jobs.use_jobs(InlineVideoJobs())
    original = lesson_video.build_lesson_video
    seen: list[str] = []

    def _build(built, config=None):
        seen.append(video_jobs.jobs.get(video_id_for(built)).status)
        source = Path(tempfile.mkdtemp()) / "o.mp4"
        source.write_bytes(b"\x00\x00\x00 ftypisom" + b"x" * 64)
        url = video_storage.storage.publish(source, video_id_for(built))
        return LessonVideo(job_id=video_id_for(built), status="ready",
                           video_url=url)

    lesson_video.build_lesson_video = _build
    try:
        final = video_jobs.jobs.submit(lesson())
        assert seen == ["rendering"], seen
        assert final.status == "ready"
    finally:
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


# --------------------------------------------------------------------------
# PHASE 6 — artifact safety
# --------------------------------------------------------------------------

def test_a_truncated_render_is_not_published():
    """§9 — non-empty is not the same claim as 'is a video'."""
    directory = temp_storage()
    try:
        store = video_storage.storage
        broken = directory / "half.mp4"
        broken.write_bytes(b"\x00\x01\x02 this is not a container at all")
        rejects(lambda: store.publish(broken, "lesson-broken"),
                ValueError, "not a readable MP4")
        assert not store.exists("lesson-broken")
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_a_failed_render_publishes_nothing_and_cleans_up():
    directory = temp_storage()
    original = lesson_video.render_visual_lesson
    try:
        def _explode(*args, **kwargs):
            raise RuntimeError("encoder died")

        lesson_video.render_visual_lesson = _explode
        video = lesson_video.build_lesson_video(lesson(), config=TINY)

        assert video.status == "failed"
        assert list(directory.glob("*.mp4")) == []
        assert list(directory.glob("mentor-render-*")) == []
    finally:
        lesson_video.render_visual_lesson = original
        shutil.rmtree(directory, ignore_errors=True)


def test_a_failed_job_exposes_no_artifact_over_http():
    directory = temp_storage()
    original = lesson_video.build_lesson_video
    runner = video_jobs.use_jobs(InlineVideoJobs())
    try:
        lesson_video.build_lesson_video = lambda built, config=None: LessonVideo(
            job_id=video_id_for(built), status="failed",
            error=VIDEO_FAILED_MESSAGE)
        failed = video_jobs.jobs.submit(lesson())

        assert failed.status == "failed"
        assert failed.video_url is None
        assert TestClient(main.app).get(
            f"/videos/{failed.job_id}.mp4").status_code == 404
    finally:
        lesson_video.build_lesson_video = original
        video_jobs.use_jobs(runner)
        shutil.rmtree(directory, ignore_errors=True)


# --------------------------------------------------------------------------
# PHASE 6 — narration degradation
# --------------------------------------------------------------------------

def test_narration_outcomes_are_distinguished_internally():
    """§10 — 'no voice configured' is not the same as 'the voice broke'."""
    from app.services.video_composer import narrate
    from app.services.tts import SilentSpeech

    place = Path(tempfile.mkdtemp())
    try:
        quiet = narrate(lesson(), place / "a", SilentSpeech())
        assert quiet.outcome == "unavailable"
        assert quiet.is_speech is False

        class Broken:
            name = "broken"

            def synthesize(self, text, destination):
                raise RuntimeError("provider rejected the key")

        broke = narrate(lesson(), place / "b", Broken())
        assert broke.outcome == "failed"
        assert broke.is_speech is False
    finally:
        shutil.rmtree(place, ignore_errors=True)


def test_a_broken_voice_still_yields_a_playable_lesson():
    directory = temp_storage()

    class Broken:
        name = "broken"

        def synthesize(self, text, destination):
            raise RuntimeError("provider rejected the key")

    previous = tts.use_speech(Broken())
    try:
        video = lesson_video.build_lesson_video(
            lesson("Broken Voice"), config=TINY)
        assert video.status == "ready", video.error
        assert video.has_audio is False
    finally:
        tts.use_speech(previous)
        shutil.rmtree(directory, ignore_errors=True)


# --------------------------------------------------------------------------
# PHASE 7 — adaptation is evidence-driven
# --------------------------------------------------------------------------

def test_re_explaining_re_plans_with_the_learners_record():
    """§13 — the next lesson is planned from evidence, not from the old plan."""
    install_stubs()
    session = start()
    captured["stub_result"] = result(0.2, "struggling", (SORTEDNESS,))
    captured["stub_decision"] = decision("re_explain")
    submit(session)

    assert captured["plan_calls"] == 2, "re_explain must re-plan"
    assert captured["plan_learner_context"] is not None
    assert captured["plan_concept_context"] is not None


def test_the_planner_is_told_which_misconception_to_target():
    """§15 — an active misconception reaches the next lesson's plan."""
    install_stubs()
    session = start()
    captured["stub_result"] = result(0.2, "struggling", (SORTEDNESS,))
    captured["stub_decision"] = decision("re_explain", target=SORTEDNESS)
    submit(session)

    assert captured["plan_reteach"] == SORTEDNESS
    assert captured["lesson_target"] == SORTEDNESS


def test_the_planner_is_told_which_style_just_failed():
    """§16 — 'try something else' needs to say what to differ from."""
    install_stubs()
    session = start()
    captured["stub_decision"] = decision("re_explain")
    submit(session)

    assert captured["plan_avoid"] == session.plan.explanation_style


def test_the_plan_the_learner_just_saw_is_not_what_gets_taught_again():
    install_stubs()
    session = start()
    captured["stub_decision"] = decision("re_explain")
    submit(session)

    assert captured["lesson_plan"].explanation_style != (
        session.plan.explanation_style
    ), "the re-teach reused the plan that already failed"


def test_the_planner_sees_the_attempt_that_caused_the_adaptation():
    """Post-update evidence, not the state before the answer."""
    install_stubs()
    session = start()
    captured["stub_result"] = result(0.2, "struggling", (SORTEDNESS,))
    submit(session)

    context = captured["plan_concept_context"]
    assert context.previous_attempts == 1, (
        "the planner read the learner's record from before the attempt"
    )
    assert SORTEDNESS in context.active_misconceptions


def test_a_mastered_learner_is_re_planned_harder_not_re_taught():
    install_stubs()
    session = start()
    captured["stub_result"] = result(0.9, "mastered", ())
    captured["stub_decision"] = decision("increase_difficulty", target=None,
                                         style=None)
    submit(session)

    assert captured["plan_raise_to"] == "beginner"
    assert captured["plan_reteach"] is None
    assert captured["plan_avoid"] is None, (
        "raising difficulty is not a reason to abandon a working style"
    )


def test_the_reteach_direction_reaches_the_real_planner_prompt():
    """The block exists and says what it is for."""
    from app.agents import learning_planner

    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent["prompt"] = prompt
        return plan()

    original = learning_planner.generate_structured
    learning_planner.generate_structured = _capture
    try:
        learning_planner.create_learning_plan(
            concept(), reteach_misconception=SORTEDNESS,
            avoid_explanation_style="diagram-driven")
    finally:
        learning_planner.generate_structured = original

    prompt = sent["prompt"]
    assert "teach it again, differently" in prompt
    assert SORTEDNESS in prompt
    assert "diagram-driven" in prompt
    assert "Choose a different one" in prompt


def test_the_reteach_direction_is_absent_without_a_decision():
    from app.agents import learning_planner

    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent["prompt"] = prompt
        return plan()

    original = learning_planner.generate_structured
    learning_planner.generate_structured = _capture
    try:
        learning_planner.create_learning_plan(concept())
    finally:
        learning_planner.generate_structured = original

    assert "teach it again, differently" not in sent["prompt"]


# --------------------------------------------------------------------------
# PHASE 7 — the adaptation trace
# --------------------------------------------------------------------------

def test_the_trace_records_what_changed_and_why():
    """§18 — adaptation is observable without an analytics database."""
    install_stubs()
    session = start()
    captured["stub_result"] = result(0.2, "struggling", (SORTEDNESS,))
    captured["stub_decision"] = decision("re_explain", target=SORTEDNESS)
    outcome = submit(session)

    trace = outcome.trace
    assert trace is not None
    assert trace.action == "re_explain"
    assert trace.targeted_misconception == SORTEDNESS
    assert trace.previous_explanation_style == session.plan.explanation_style
    assert trace.next_explanation_style != trace.previous_explanation_style
    assert trace.next_lesson_title == outcome.next_visual_lesson.title
    assert trace.mastery_after == 0.2


def test_the_trace_shows_the_evidence_the_decision_had():
    install_stubs()
    session = start()
    captured["stub_result"] = result(0.2, "struggling", (SORTEDNESS,))
    submit(session)

    # a second sitting, where the misconception is now on record
    session = start()
    outcome = submit(session)

    assert SORTEDNESS in outcome.trace.active_misconceptions_before
    assert outcome.trace.mastery_before == 0.2


def test_a_trace_exists_even_when_nothing_new_was_taught():
    install_stubs()
    captured["stub_result"] = result(0.9, "mastered", ())
    captured["stub_decision"] = decision("reassess", target=None, style=None)
    outcome = submit(start())

    assert outcome.trace.action == "reassess"
    assert outcome.trace.next_lesson_title is None


# --------------------------------------------------------------------------
# PHASE 7 — the renderer stays learner-agnostic
# --------------------------------------------------------------------------

def test_no_renderer_module_knows_anything_about_learners():
    """§17 — adaptation happens before rendering, never inside it."""
    import ast

    from app.services import video_layout, video_renderer

    for module in (video_layout, video_renderer):
        source = Path(module.__file__).read_text(encoding="utf-8")
        imported: set[str] = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
            elif isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)

        for banned in ("learner", "adaptation", "assessment", "orchestr"):
            assert not any(banned in name for name in imported), (
                f"{module.__name__} imports {banned}"
            )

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
        for banned in ("mastery", "misconception", "learner_id"):
            assert banned not in code, f"{module.__name__} reads {banned}"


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
