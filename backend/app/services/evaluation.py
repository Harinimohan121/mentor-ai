"""Deterministic checks on what Mentor produced.

This is engineering evidence, not a claim about teaching. Every check
here is a structural or artifact-level fact that can be verified by
reading a file or a model — the lesson has the sections it should, the
video has the streams it should, the adaptation did what its own
decision said it would.

What it deliberately does not do:

  It does not score quality. There is no defensible way to turn "this
  lesson has five scenes and valid references" into 87/100, so no number
  is invented. A report is a list of named checks that passed or did not.

  It does not judge pedagogy. Whether a lesson teaches well is not
  something a validator can know, and saying otherwise would dress an
  assertion up as a measurement.

  It does not call a model. Asking one language model to grade another
  would make the result non-deterministic and unfalsifiable at once.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from app.models.learning import (
    AdaptationOutcome,
    ConceptAnalysis,
    LearnerAssessment,
    VisualLesson,
    VisualLessonInvalid,
    validate_visual_lesson,
)
from app.models.video import LessonVideo
from app.services.video_layout import (
    SUPPORTED_KINDS,
    UnsupportedElementKind,
    VideoRenderConfig,
    layout_lesson,
)

Severity = Literal["pass", "warn", "fail"]


@dataclass(frozen=True)
class Check:
    """One named, deterministic observation."""

    name: str
    severity: Severity
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.severity != "fail"


@dataclass
class EvaluationResult:
    """What a set of checks found.

    `passed` is true when nothing failed. Warnings do not fail a report:
    they mark things worth a human's attention that are not defects —
    a lesson with two scenes is valid but thin, and calling that a
    failure would make the report useless for the case it is for.
    """

    subject: str
    checks: list[Check] = field(default_factory=list)
    metrics: dict[str, float | int | str] = field(default_factory=dict)

    def record(self, name: str, severity: Severity, detail: str = "") -> None:
        self.checks.append(Check(name, severity, detail))

    def expect(self, name: str, condition: bool, detail: str = "") -> bool:
        self.record(name, "pass" if condition else "fail", detail)
        return condition

    def prefer(self, name: str, condition: bool, detail: str = "") -> bool:
        self.record(name, "pass" if condition else "warn", detail)
        return condition

    @property
    def passed(self) -> bool:
        return all(check.ok for check in self.checks)

    @property
    def failures(self) -> list[Check]:
        return [c for c in self.checks if c.severity == "fail"]

    @property
    def warnings(self) -> list[Check]:
        return [c for c in self.checks if c.severity == "warn"]

    def summary(self) -> str:
        return (
            f"{self.subject}: "
            f"{sum(1 for c in self.checks if c.severity == 'pass')} passed, "
            f"{len(self.warnings)} warnings, {len(self.failures)} failures"
        )


# --------------------------------------------------------------------------
# lessons
# --------------------------------------------------------------------------

# Below this a lesson is thin rather than wrong. Warned about, not failed.
_COMFORTABLE_SCENES = 3
_LONG_CAPTION = 120


def evaluate_visual_lesson(
    lesson: VisualLesson,
    config: VideoRenderConfig | None = None,
) -> EvaluationResult:
    """Check a lesson is structurally sound and actually renderable.

    Two different questions, both answerable without a model. The first
    is the contract's own — validate_visual_lesson already enforces ids,
    references and non-blank text, so it is reused rather than
    reimplemented. The second is whether the renderer can draw it, which
    is answered by laying it out and seeing.
    """
    report = EvaluationResult(subject=f"lesson:{lesson.title}")
    config = config or VideoRenderConfig()

    report.expect("title_present", bool(lesson.title.strip()))
    report.expect("introduction_present", bool(lesson.introduction.strip()))
    report.expect("has_scenes", bool(lesson.scenes))

    try:
        validate_visual_lesson(lesson)
        report.record("contract_valid", "pass")
    except VisualLessonInvalid as exc:
        report.record("contract_valid", "fail", str(exc))

    report.prefer(
        "enough_scenes_to_develop_an_idea",
        len(lesson.scenes) >= _COMFORTABLE_SCENES,
        f"{len(lesson.scenes)} scenes",
    )

    kinds: set[str] = set()
    long_captions: list[str] = []
    for scene in lesson.scenes:
        kinds.update(element.kind for element in scene.elements)
        if len(scene.caption) > _LONG_CAPTION:
            long_captions.append(scene.scene_id)

    report.expect(
        "all_primitives_supported",
        kinds <= SUPPORTED_KINDS,
        f"unsupported: {sorted(kinds - SUPPORTED_KINDS)}" if kinds - SUPPORTED_KINDS else "",
    )
    report.prefer(
        "captions_short_enough_to_read",
        not long_captions,
        f"over {_LONG_CAPTION} chars: {long_captions}",
    )
    report.prefer(
        "every_scene_narrated",
        all(scene.narration.strip() for scene in lesson.scenes),
    )
    report.prefer(
        "caption_and_narration_differ",
        all(
            scene.caption.strip() != scene.narration.strip()
            for scene in lesson.scenes
        ),
        "a caption that repeats the narration wastes the screen",
    )

    # Does it actually lay out? This is the check that catches an
    # element referring to something the renderer cannot place.
    try:
        layouts = layout_lesson(lesson, config)
        report.record("renderable", "pass")

        overflowing = [
            layout.scene_id
            for layout in layouts
            for placed in layout.elements
            if placed.box.y < config.stage_top()
            or placed.box.bottom > config.stage_bottom()
        ]
        report.prefer(
            "nothing_overflows_the_stage",
            not overflowing,
            f"scenes: {sorted(set(overflowing))}" if overflowing else "",
        )
    except (UnsupportedElementKind, Exception) as exc:  # noqa: BLE001
        report.record("renderable", "fail", f"{type(exc).__name__}: {exc}")

    report.metrics.update(
        scenes=len(lesson.scenes),
        elements=sum(len(scene.elements) for scene in lesson.scenes),
        distinct_element_ids=len(
            {e.id for scene in lesson.scenes for e in scene.elements}
        ),
        kinds_used=", ".join(sorted(kinds)),
        narration_characters=sum(len(s.narration) for s in lesson.scenes),
    )
    return report


# --------------------------------------------------------------------------
# videos
# --------------------------------------------------------------------------

def evaluate_video_file(
    path: Path,
    config: VideoRenderConfig | None = None,
    expect_audio: bool | None = None,
) -> EvaluationResult:
    """Check a rendered file is a video of the shape it claims to be.

    Asks ffmpeg rather than trusting the encoder's exit status: 'the
    command returned 0' and 'the file has a video stream at the right
    size' are different claims, and only the second is worth reporting.
    """
    report = EvaluationResult(subject=f"video:{path.name}")
    config = config or VideoRenderConfig()

    if not report.expect("file_exists", path.is_file()):
        return report
    size = path.stat().st_size
    report.expect("file_not_empty", size > 0, f"{size} bytes")
    report.metrics["bytes"] = size

    head = path.read_bytes()[:16]
    report.expect("mp4_container", b"ftyp" in head)

    probe = subprocess.run(
        [_ffmpeg(), "-hide_banner", "-i", str(path)],
        capture_output=True, text=True,
    )
    output = probe.stderr

    report.expect("has_video_stream", "Video:" in output)

    resolution = f"{config.width}x{config.height}"
    report.expect(
        "expected_resolution", resolution in output, f"expected {resolution}"
    )
    report.expect(
        "expected_frame_rate",
        f"{config.fps} fps" in output,
        f"expected {config.fps} fps",
    )

    has_audio = "Audio:" in output
    report.metrics["has_audio"] = has_audio
    if expect_audio is True:
        report.expect("has_audio_stream", has_audio)
    elif expect_audio is False:
        report.expect("no_unexpected_audio", not has_audio)

    for line in output.splitlines():
        if "Duration:" in line:
            report.metrics["duration"] = line.split("Duration:")[1].split(",")[0].strip()
            break

    return report


def evaluate_lesson_video(
    video: LessonVideo, storage=None
) -> EvaluationResult:
    """Check a job's reported state matches what is actually on disk.

    The job-consistency check: READY must have an artifact, and FAILED
    must not have published one.
    """
    from app.services import video_storage

    storage = storage or video_storage.storage
    report = EvaluationResult(subject=f"job:{video.job_id}")

    report.expect("job_id_present", bool(video.job_id))
    report.expect(
        "status_known",
        video.status in ("queued", "rendering", "ready", "failed"),
        video.status,
    )

    if video.status == "ready":
        report.expect("ready_has_url", bool(video.video_url))
        report.expect(
            "ready_artifact_exists", storage.exists(video.job_id),
            "a READY job whose file is missing is worse than a failed one",
        )
        report.expect("ready_has_no_error", video.error is None)
    elif video.status == "failed":
        report.expect("failed_has_no_url", video.video_url is None)
        report.expect(
            "failed_published_nothing", not storage.exists(video.job_id)
        )
        report.expect("failed_explains_itself", bool(video.error))
    else:
        report.expect("pending_has_no_url", video.video_url is None)

    report.metrics["status"] = video.status
    return report


# --------------------------------------------------------------------------
# adaptation
# --------------------------------------------------------------------------

def evaluate_adaptation(outcome: AdaptationOutcome) -> EvaluationResult:
    """Check an adaptation did what its own decision said it would.

    Internal consistency, not pedagogical judgement: whether re_explain
    produced a lesson, whether a struggling learner was advanced, whether
    the trace matches the outcome it describes.
    """
    report = EvaluationResult(subject=f"adaptation:{outcome.decision.action}")
    action = outcome.decision.action

    report.expect("assessment_result_present", outcome.result is not None)
    report.expect("review_present", bool(outcome.review.outcomes))
    report.expect("learner_updated", bool(outcome.learner.learning_history))
    report.expect("decision_present", bool(outcome.decision.reason))

    teaches = action in ("re_explain", "increase_difficulty")
    if teaches:
        if outcome.next_lesson.status == "generated":
            report.expect(
                "teaching_action_produced_a_lesson",
                outcome.next_visual_lesson is not None,
            )
            report.expect(
                "lesson_and_frames_agree",
                outcome.next_visual_explanation is not None
                and outcome.next_visual_lesson is not None
                and outcome.next_visual_explanation.model_dump()
                == outcome.next_visual_lesson.for_frames().model_dump(),
            )
        else:
            report.record(
                "next_lesson_unavailable", "warn",
                "generation failed; the committed result still stands",
            )
            report.expect(
                "failure_is_stated_not_hidden",
                outcome.next_lesson.status == "unavailable"
                and bool(outcome.next_lesson.reason),
            )
    else:
        report.expect(
            "non_teaching_action_rendered_nothing",
            outcome.next_visual_lesson is None and outcome.next_video is None,
        )
        report.expect(
            "non_teaching_action_says_not_required",
            outcome.next_lesson.status == "not_required",
        )

    # The guard the adaptation agent already enforces, re-checked on the
    # finished outcome rather than on the decision alone.
    report.expect(
        "struggling_learner_not_advanced",
        not (
            outcome.result.understanding == "struggling"
            and action in ("move_to_next", "increase_difficulty")
        ),
    )

    if outcome.trace is not None:
        report.expect("trace_matches_action", outcome.trace.action == action)
        report.expect(
            "trace_names_the_next_lesson",
            (outcome.trace.next_lesson_title is None)
            == (outcome.next_visual_lesson is None),
        )
        if action == "re_explain" and outcome.next_visual_lesson is not None:
            report.prefer(
                "re_explanation_changed_strategy",
                outcome.trace.next_explanation_style
                != outcome.trace.previous_explanation_style,
                "re-teaching the same way is the same attempt",
            )
        report.metrics["mastery_before"] = outcome.trace.mastery_before or 0.0
        report.metrics["mastery_after"] = outcome.trace.mastery_after or 0.0

    report.metrics.update(
        action=action,
        understanding=outcome.result.understanding,
        score=outcome.result.score,
        correct=f"{outcome.review.correct_count}/{outcome.review.total_questions}",
    )
    return report


# --------------------------------------------------------------------------
# assessment alignment
# --------------------------------------------------------------------------

def evaluate_assessment_alignment(
    concept: ConceptAnalysis, assessment: LearnerAssessment
) -> EvaluationResult:
    """Check the questions are usable and cover more than one kind of thinking.

    Alignment here means structural alignment — the set exists, is within
    its cap, offers real choices, and is not five definition questions.
    Whether a question is *good* is not something this can know.
    """
    report = EvaluationResult(subject=f"assessment:{concept.concept}")
    questions = assessment.questions

    report.expect("has_questions", bool(questions))
    report.expect("within_cap", len(questions) <= 5, f"{len(questions)} questions")
    report.expect(
        "numbered_from_one",
        [q.number for q in questions] == list(range(1, len(questions) + 1)),
    )
    report.expect(
        "every_question_offers_choices",
        all(len(q.options) >= 2 for q in questions),
    )
    report.expect(
        "no_answer_key_leaked",
        "correct_option_id" not in assessment.model_dump_json(),
    )

    kinds = {q.type for q in questions}
    report.prefer(
        "more_than_one_kind_of_question",
        len(kinds) > 1,
        f"types: {sorted(kinds)}",
    )
    report.prefer(
        "not_mostly_recall",
        sum(1 for q in questions if q.type == "recall") <= 1,
    )

    report.metrics.update(
        questions=len(questions), question_types=", ".join(sorted(kinds))
    )
    return report


def _ffmpeg() -> str:
    from imageio_ffmpeg import get_ffmpeg_exe

    return get_ffmpeg_exe()
