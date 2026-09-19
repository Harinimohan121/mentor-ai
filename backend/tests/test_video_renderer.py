"""Tests for the deterministic VisualLesson -> MP4 renderer.

The rules under test:

  - the renderer decides every pixel; the lesson decides none of them
  - the same lesson renders identically every time
  - element identity across scenes drives what fades in and out
  - an unsupported kind fails loudly rather than being mis-drawn
  - no Gemini, ever

Almost everything here is checked without encoding anything: layout,
timing, identity and frame counts are arithmetic over a lesson, so they
are tested as arithmetic. Exactly one test writes an MP4, and it writes
the smallest one the contract allows.

Run:  .venv/Scripts/python.exe tests/test_video_renderer.py
"""

import ast
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.models.learning import (
    LessonElement,
    LessonScene,
    VisualLesson,
    VisualLessonInvalid,
)
from app.services import video_renderer
from app.services.video_layout import (
    Box,
    SUPPORTED_KINDS,
    UnsupportedElementKind,
    VideoRenderConfig,
    build_timeline,
    diff_scenes,
    layout_array,
    layout_label,
    layout_lesson,
    layout_pointer,
    layout_scene,
    scene_duration,
    total_duration,
)
from app.services.video_renderer import (
    RenderError,
    default_output_path,
    frame_count,
    iter_frames,
    render_scene_frame,
    render_transition_frame,
    render_visual_lesson,
    safe_slug,
    wrap_text,
)

CONFIG = VideoRenderConfig()


def video_layout_module():
    from app.services import video_layout

    return video_layout

# A configuration that encodes in well under a second: two short scenes
# at a low frame rate and a small canvas. Used by the one test that
# actually writes a file.
TINY = VideoRenderConfig(
    width=320, height=180, fps=6,
    min_scene_seconds=0.2, max_scene_seconds=0.4,
    narration_chars_per_second=10_000.0,
    fade_seconds=0.2,
    margin=12, title_band_height=24, caption_band_height=44,
    cell_width=34, cell_height=30, cell_gap=6,
    attachment_gap=6, attached_height=14,
    title_size=10, caption_size=12, caption_key_size=13,
    cell_size=14, text_size=12, attached_size=9,
)


# --------------------------------------------------------------------------
# fixtures
# --------------------------------------------------------------------------

def element(id="array_0", kind="array", value="4", state="default",
            target_id=None):
    return LessonElement(
        id=id, kind=kind, value=value, state=state, target_id=target_id
    )


def scene(scene_id="s1", purpose="step", elements=None, caption="A caption.",
          narration="A narration sentence.", emphasis="normal"):
    return LessonScene(
        scene_id=scene_id, purpose=purpose,
        elements=list(elements) if elements is not None else [element()],
        caption=caption, narration=narration, emphasis=emphasis,
    )


def lesson(scenes=None, title="A lesson", introduction="An introduction."):
    return VisualLesson(
        title=title, introduction=introduction,
        scenes=list(scenes) if scenes is not None else [
            scene(scene_id="s1"), scene(scene_id="s2"),
        ],
    )


def cells(values, states=None):
    states = states or ["default"] * len(values)
    return [
        element(id=f"array_{i}", value=str(v), state=s)
        for i, (v, s) in enumerate(zip(values, states))
    ]


def binary_search_lesson():
    """The manual-verification lesson: an array, a pointer, and a muting."""
    return VisualLesson(
        title="Binary Search",
        introduction="Watch the search space halve.",
        scenes=[
            LessonScene(
                scene_id="start", purpose="setup",
                elements=cells([4, 7, 12, 18]),
                caption="Start with the sorted array",
                narration="Here is a sorted array of four values.",
            ),
            LessonScene(
                scene_id="check_middle", purpose="step", emphasis="key",
                elements=cells(
                    [4, 7, 12, 18],
                    ["default", "default", "highlighted", "default"],
                ) + [
                    element(id="mid", kind="pointer", value="mid",
                            state="highlighted", target_id="array_2"),
                ],
                caption="Check the middle element",
                narration="We compare the target with the middle value.",
            ),
            LessonScene(
                scene_id="eliminate_left", purpose="result",
                elements=cells(
                    [4, 7, 12, 18],
                    ["muted", "muted", "active", "default"],
                ),
                caption="Eliminate the left half",
                narration="Everything to the left can be set aside.",
            ),
        ],
    )


def rejects(call, exception, fragment):
    try:
        call()
    except exception as exc:
        assert fragment in str(exc), (fragment, str(exc))
    else:
        raise AssertionError(f"expected rejection: {fragment}")


# These modules describe their own boundaries in their docstrings — the
# renderer's says it never imports Gemini, the layout module's says it
# draws nothing — so a plain substring search over the source finds the
# promise and reports it as the violation. These two read the code
# instead: imports from the AST, and the body with every docstring and
# comment removed.

def _source_of(module_or_path) -> str:
    path = getattr(module_or_path, "__file__", module_or_path)
    return Path(path).read_text(encoding="utf-8")


def imported_modules(module_or_path) -> set[str]:
    """Every module name imported, however it was written."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(_source_of(module_or_path))):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


def code_without_prose(module_or_path) -> str:
    """The source with docstrings and comments stripped out."""
    tree = ast.parse(_source_of(module_or_path))
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if not isinstance(body, list) or not body:
            continue
        first = body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            body.pop(0)
    return ast.unparse(tree)


# --------------------------------------------------------------------------
# configuration is the renderer's, fixed, and not the lesson's
# --------------------------------------------------------------------------

def test_the_default_video_specification_is_fixed():
    assert CONFIG.width == 1280
    assert CONFIG.height == 720
    assert CONFIG.fps == 30


def test_the_configuration_is_immutable():
    """A render cannot reconfigure itself part way through."""
    try:
        CONFIG.width = 640  # type: ignore[misc]
    except Exception:
        pass
    else:
        raise AssertionError("VideoRenderConfig must be frozen")
    assert CONFIG.width == 1280


def test_two_default_configs_are_equal():
    assert VideoRenderConfig() == VideoRenderConfig()


def test_no_rendering_setting_can_come_from_a_lesson():
    """The §16 boundary, checked on the contract itself."""
    renderer_owned = {
        "width", "height", "fps", "resolution", "codec", "bitrate",
        "margin", "font", "font_size", "color", "colour", "x", "y",
        "duration", "fade_seconds", "transition",
    }
    for model in (LessonElement, LessonScene, VisualLesson):
        leaked = renderer_owned & set(model.model_fields)
        assert not leaked, f"{model.__name__} can dictate {leaked}"


def test_the_renderer_never_reaches_gemini():
    """Structural: the module cannot call what it does not import."""
    for module in (video_renderer, video_layout_module()):
        imports = imported_modules(module)
        assert not any("gemini" in name for name in imports), imports
        assert not any("genai" in name for name in imports), imports

        code = code_without_prose(module)
        for banned in ("generate_structured", "generate_reply", "genai"):
            assert banned not in code, f"{banned} in {Path(module.__file__).name}"


def test_the_renderer_contains_no_randomness():
    """§6 — same lesson, same video, every time."""
    for module in (video_renderer, video_layout_module()):
        imports = imported_modules(module)
        for banned in ("random", "uuid", "secrets", "time", "datetime"):
            assert banned not in imports, f"{banned} imported by {module}"

        code = code_without_prose(module)
        for banned in ("random.", "uuid", "shuffle", "time.time",
                       "datetime.now"):
            assert banned not in code, f"{banned} in {Path(module.__file__).name}"


# --------------------------------------------------------------------------
# timing
# --------------------------------------------------------------------------

def test_scene_duration_grows_with_narration_length():
    short = scene(narration="Short.")
    long = scene(narration="A considerably longer narration sentence. " * 3)
    assert scene_duration(long, CONFIG) > scene_duration(short, CONFIG)


def test_scene_duration_follows_the_documented_formula():
    narration = "x" * 60
    expected = CONFIG.min_scene_seconds + 60 / CONFIG.narration_chars_per_second
    assert scene_duration(scene(narration=narration), CONFIG) == expected


def test_scene_duration_is_clamped_at_both_ends():
    assert scene_duration(scene(narration="."), CONFIG) >= CONFIG.min_scene_seconds
    huge = scene(narration="x" * 100_000)
    assert scene_duration(huge, CONFIG) == CONFIG.max_scene_seconds


def test_a_key_scene_is_held_longer():
    plain = scene(narration="Same narration.", emphasis="normal")
    keyed = scene(narration="Same narration.", emphasis="key")
    assert scene_duration(keyed, CONFIG) == (
        scene_duration(plain, CONFIG) + CONFIG.key_scene_bonus_seconds
    )


def test_timing_is_deterministic():
    built = binary_search_lesson()
    assert build_timeline(built, CONFIG) == build_timeline(built, CONFIG)


def test_the_first_scene_does_not_fade_in():
    timeline = build_timeline(binary_search_lesson(), CONFIG)
    assert timeline[0].fade_in_seconds == 0.0
    assert all(t.fade_in_seconds == CONFIG.fade_seconds for t in timeline[1:])


def test_total_duration_is_the_sum_of_the_timeline():
    built = binary_search_lesson()
    timeline = build_timeline(built, CONFIG)
    assert total_duration(built, CONFIG) == sum(
        t.hold_seconds + t.fade_in_seconds for t in timeline
    )


def test_timing_never_reads_a_field_the_lesson_could_set():
    """Duration is derived, so VisualLesson still carries no timing."""
    for model in (LessonElement, LessonScene, VisualLesson):
        assert "duration" not in model.model_fields


# --------------------------------------------------------------------------
# layout
# --------------------------------------------------------------------------

def test_an_array_row_is_centred_and_evenly_spaced():
    boxes = layout_array(cells([1, 2, 3, 4]), CONFIG, top=200)
    assert len(boxes) == 4

    gaps = {
        boxes[i + 1].x - boxes[i].right for i in range(len(boxes) - 1)
    }
    assert gaps == {CONFIG.cell_gap}

    span_left, span_right = boxes[0].x, boxes[-1].right
    assert abs((span_left) - (CONFIG.width - span_right)) <= 1, "centred"


def test_array_cells_all_share_a_size_and_a_row():
    boxes = layout_array(cells([1, 2, 3]), CONFIG, top=200)
    assert {b.width for b in boxes} == {CONFIG.cell_width}
    assert {b.height for b in boxes} == {CONFIG.cell_height}
    assert {b.y for b in boxes} == {200}


def test_an_empty_array_lays_out_to_nothing():
    assert layout_array([], CONFIG, top=200) == []


def test_layout_is_deterministic():
    built = binary_search_lesson()
    assert layout_lesson(built, CONFIG) == layout_lesson(built, CONFIG)


def test_a_pointer_sits_under_its_target_and_is_horizontally_centred_on_it():
    laid = layout_scene(binary_search_lesson().scenes[1], CONFIG)
    placed = laid.by_id()
    pointer, target = placed["mid"], placed["array_2"]

    assert pointer.target_box == target.box
    assert pointer.box.center_x == target.box.center_x
    assert pointer.box.y > target.box.bottom, "below, not over"


def test_a_label_sits_under_its_target():
    laid = layout_scene(scene(elements=[
        element(id="array_0", value="4"),
        element(id="low", kind="label", value="low", target_id="array_0"),
    ]), CONFIG)
    placed = laid.by_id()
    assert placed["low"].box.center_x == placed["array_0"].box.center_x
    assert placed["low"].box.y > placed["array_0"].box.bottom


def test_label_and_pointer_layout_helpers_agree_with_their_target():
    target = Box(x=400, y=300, width=88, height=88)
    for box in (layout_label(target, CONFIG), layout_pointer(target, CONFIG)):
        assert box.center_x == target.center_x
        assert box.y == target.bottom + CONFIG.attachment_gap


def test_text_elements_stack_without_overlapping():
    laid = layout_scene(scene(elements=[
        element(id="t1", kind="text", value="First line of teaching."),
        element(id="t2", kind="text", value="Second line of teaching."),
    ]), CONFIG)
    placed = laid.by_id()
    assert placed["t2"].box.y >= placed["t1"].box.bottom


def test_everything_stays_inside_the_stage():
    """Nothing may be drawn over the title band or the caption band."""
    for laid in layout_lesson(binary_search_lesson(), CONFIG):
        for placed in laid.elements:
            assert placed.box.y >= CONFIG.stage_top(), placed.id
            assert placed.box.bottom <= CONFIG.stage_bottom(), placed.id
            assert placed.box.x >= 0 and placed.box.right <= CONFIG.width


def test_an_attached_element_with_no_target_still_gets_a_place():
    """target_id is optional in the contract, so this must not crash."""
    laid = layout_scene(scene(elements=[
        element(id="loose", kind="label", value="unattached"),
    ]), CONFIG)
    placed = laid.by_id()["loose"]
    assert placed.target_box is None
    assert placed.box.width > 0


def test_layout_preserves_the_scenes_element_order():
    built = binary_search_lesson().scenes[1]
    laid = layout_scene(built, CONFIG)
    assert [p.id for p in laid.elements] == [e.id for e in built.elements]


def test_layout_carries_value_state_and_caption_through_unchanged():
    laid = layout_scene(binary_search_lesson().scenes[2], CONFIG)
    placed = laid.by_id()
    assert placed["array_0"].state == "muted"
    assert placed["array_2"].state == "active"
    assert placed["array_2"].value == "12"
    assert laid.caption == "Eliminate the left half"


# --------------------------------------------------------------------------
# supported and unsupported kinds
# --------------------------------------------------------------------------

def test_exactly_the_five_phase_2a_kinds_are_supported():
    assert SUPPORTED_KINDS == frozenset(
        {"array", "text", "pointer", "label", "arrow"}
    )


def test_each_supported_kind_lays_out():
    for kind in sorted(SUPPORTED_KINDS):
        elements = [element(id="anchor", value="4")]
        if kind != "array":
            elements.append(
                element(id="subject", kind=kind, value="v",
                        target_id="anchor" if kind != "text" else None)
            )
        laid = layout_scene(scene(elements=elements), CONFIG)
        assert len(laid.elements) == len(elements), kind


def test_each_unsupported_kind_fails_loudly():
    """§22 — never a silently wrong picture."""
    for kind in ("group", "code", "stack", "node"):
        rejects(
            lambda k=kind: layout_scene(
                scene(elements=[element(id="x", kind=k, value="v")]), CONFIG
            ),
            UnsupportedElementKind, "cannot draw yet",
        )


def test_an_unsupported_kind_names_itself_and_the_alternatives():
    try:
        layout_scene(scene(elements=[element(id="x", kind="stack", value="v")]),
                     CONFIG)
    except UnsupportedElementKind as exc:
        message = str(exc)
        assert "'stack'" in message
        assert "'array'" in message, "the error should say what IS supported"
    else:
        raise AssertionError("expected a refusal")


def test_an_unsupported_kind_is_caught_before_any_encoding():
    built = lesson(scenes=[
        scene(scene_id="s1"),
        scene(scene_id="s2", elements=[element(id="n", kind="node", value="v")]),
    ])
    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory) / "never-written.mp4"
        rejects(
            lambda: render_visual_lesson(built, target, config=TINY),
            UnsupportedElementKind, "cannot draw yet",
        )
        assert not target.exists(), "nothing may be written for a bad lesson"


# --------------------------------------------------------------------------
# element identity across scenes
# --------------------------------------------------------------------------

def test_the_same_id_in_two_scenes_is_one_element():
    laid = layout_lesson(binary_search_lesson(), CONFIG)
    diff = diff_scenes(laid[0], laid[1])
    assert "array_0" in diff.persisting
    assert "array_0" not in diff.entering
    assert "array_0" not in diff.leaving


def test_a_new_element_is_reported_as_entering():
    laid = layout_lesson(binary_search_lesson(), CONFIG)
    assert diff_scenes(laid[0], laid[1]).entering == ("mid",)


def test_a_departed_element_is_reported_as_leaving():
    laid = layout_lesson(binary_search_lesson(), CONFIG)
    assert diff_scenes(laid[1], laid[2]).leaving == ("mid",)


def test_the_first_scene_has_everything_entering():
    laid = layout_lesson(binary_search_lesson(), CONFIG)
    diff = diff_scenes(None, laid[0])
    assert diff.entering == tuple(p.id for p in laid[0].elements)
    assert diff.persisting == () and diff.leaving == ()


def test_a_persisting_element_that_changes_state_is_not_treated_as_new():
    """§11 — identity is the id, not the appearance."""
    laid = layout_lesson(binary_search_lesson(), CONFIG)
    diff = diff_scenes(laid[1], laid[2])
    assert "array_0" in diff.persisting
    assert laid[1].by_id()["array_0"].state == "default"
    assert laid[2].by_id()["array_0"].state == "muted"


def test_the_shrinking_array_case_from_the_phase_1_live_run():
    """Seven elements down to three: the rest are removed, not an error."""
    built = lesson(scenes=[
        scene(scene_id="wide", elements=cells([1, 2, 3, 4, 5, 6, 7])),
        scene(scene_id="narrow", elements=cells([1, 2, 3])[:3]),
    ])
    laid = layout_lesson(built, CONFIG)
    diff = diff_scenes(laid[0], laid[1])
    assert diff.persisting == ("array_0", "array_1", "array_2")
    assert diff.leaving == ("array_3", "array_4", "array_5", "array_6")
    assert diff.entering == ()


def test_diff_order_is_stable():
    laid = layout_lesson(binary_search_lesson(), CONFIG)
    assert diff_scenes(laid[0], laid[1]) == diff_scenes(laid[0], laid[1])


# --------------------------------------------------------------------------
# state rendering
# --------------------------------------------------------------------------

def test_every_lesson_state_has_a_renderer_style():
    from typing import get_args
    from app.models.learning import VisualState

    assert set(video_renderer.STATE_STYLES) == set(get_args(VisualState))


def test_the_four_states_are_visually_distinguishable():
    styles = video_renderer.STATE_STYLES
    borders = {name: style.border for name, style in styles.items()}
    assert len(set(borders.values())) >= 3, borders
    assert styles["muted"].opacity < styles["default"].opacity
    assert styles["active"].border_width > styles["default"].border_width
    assert styles["highlighted"].lift < 0, "emphasis is not colour alone"
    assert styles["active"].lift < styles["highlighted"].lift


def test_a_frame_differs_by_state():
    """The states are not merely defined; they reach the pixels."""
    laid_default = layout_scene(scene(elements=cells([4], ["default"])), CONFIG)
    laid_active = layout_scene(scene(elements=cells([4], ["active"])), CONFIG)

    a = render_scene_frame("T", laid_default, CONFIG).tobytes()
    b = render_scene_frame("T", laid_active, CONFIG).tobytes()
    assert a != b


def test_each_state_produces_a_distinct_frame():
    frames = {
        state: render_scene_frame(
            "T", layout_scene(scene(elements=cells([4], [state])), CONFIG),
            CONFIG,
        ).tobytes()
        for state in ("default", "highlighted", "active", "muted")
    }
    assert len(set(frames.values())) == 4, "two states look identical"


# --------------------------------------------------------------------------
# frames and transitions
# --------------------------------------------------------------------------

def test_a_scene_frame_is_the_configured_size():
    laid = layout_scene(scene(), CONFIG)
    frame = render_scene_frame("Title", laid, CONFIG)
    assert frame.size == (CONFIG.width, CONFIG.height)


def test_rendering_the_same_frame_twice_is_byte_identical():
    laid = layout_scene(binary_search_lesson().scenes[1], CONFIG)
    first = render_scene_frame("Binary Search", laid, CONFIG).tobytes()
    second = render_scene_frame("Binary Search", laid, CONFIG).tobytes()
    assert first == second


def test_a_transition_frame_renders_without_crashing():
    laid = layout_lesson(binary_search_lesson(), CONFIG)
    diff = diff_scenes(laid[1], laid[2])
    for progress in (0.0, 0.25, 0.5, 0.75, 1.0):
        frame = render_transition_frame(
            "Binary Search", laid[1], laid[2], diff, progress, CONFIG
        )
        assert frame.size == (CONFIG.width, CONFIG.height)


def test_a_transition_moves_from_one_scene_toward_the_other():
    laid = layout_lesson(binary_search_lesson(), CONFIG)
    diff = diff_scenes(laid[1], laid[2])

    start = render_transition_frame(
        "T", laid[1], laid[2], diff, 0.0, CONFIG).tobytes()
    middle = render_transition_frame(
        "T", laid[1], laid[2], diff, 0.5, CONFIG).tobytes()
    end = render_transition_frame(
        "T", laid[1], laid[2], diff, 1.0, CONFIG).tobytes()

    assert start != middle != end
    assert end == render_scene_frame("T", laid[2], CONFIG).tobytes(), (
        "a completed transition must land exactly on the next scene"
    )


def test_transition_progress_is_clamped():
    laid = layout_lesson(binary_search_lesson(), CONFIG)
    diff = diff_scenes(laid[0], laid[1])
    below = render_transition_frame("T", laid[0], laid[1], diff, -5.0, CONFIG)
    at_zero = render_transition_frame("T", laid[0], laid[1], diff, 0.0, CONFIG)
    assert below.tobytes() == at_zero.tobytes()


def test_frame_count_matches_the_frames_produced():
    built = lesson(scenes=[scene(scene_id="a"), scene(scene_id="b")])
    predicted = frame_count(built, TINY)
    produced = sum(1 for _ in iter_frames(built, TINY))
    assert predicted == produced


def test_a_lesson_produces_frames_for_every_scene():
    built = binary_search_lesson()
    assert frame_count(built, TINY) >= len(built.scenes)


def test_the_frame_sequence_is_reproducible():
    built = lesson(scenes=[scene(scene_id="a"), scene(scene_id="b")])
    first = [f.tobytes() for f in iter_frames(built, TINY)]
    second = [f.tobytes() for f in iter_frames(built, TINY)]
    assert first == second, "the same lesson must render the same frames"


# --------------------------------------------------------------------------
# captions
# --------------------------------------------------------------------------

def test_the_caption_is_drawn_and_the_narration_is_not():
    """§18 — narration paces the scene; it does not appear on screen."""
    shared = dict(
        scene_id="s", elements=[element()],
        narration="A very distinctive narration that must never be drawn.",
    )
    one = render_scene_frame(
        "T", layout_scene(LessonScene(purpose="step", caption="First caption.",
                                      **shared), CONFIG), CONFIG).tobytes()
    two = render_scene_frame(
        "T", layout_scene(LessonScene(purpose="step", caption="Second caption.",
                                      **shared), CONFIG), CONFIG).tobytes()
    assert one != two, "the caption reaches the pixels"

    # the same caption with different narration must look identical
    a = render_scene_frame("T", layout_scene(LessonScene(
        scene_id="s", purpose="step", elements=[element()],
        caption="Same caption.", narration="Narration A."), CONFIG),
        CONFIG).tobytes()
    b = render_scene_frame("T", layout_scene(LessonScene(
        scene_id="s", purpose="step", elements=[element()],
        caption="Same caption.", narration="A completely different narration."),
        CONFIG), CONFIG).tobytes()
    assert a == b, "narration must not be drawn"


def test_word_wrap_respects_the_width_and_is_deterministic():
    font = video_renderer._font(28)
    text = "A reasonably long caption that will certainly need wrapping here."
    lines = wrap_text(text, font, 320)
    assert len(lines) > 1
    assert lines == wrap_text(text, font, 320)
    assert " ".join(lines) == text, "wrapping must not lose or add words"
    for line in lines[:-1]:
        assert font.getlength(line) <= 320


def test_wrapping_empty_text_yields_no_lines():
    assert wrap_text("   ", video_renderer._font(20), 300) == []


# --------------------------------------------------------------------------
# emphasis
# --------------------------------------------------------------------------

def test_a_key_scene_looks_different_from_a_normal_one():
    plain = layout_scene(scene(caption="Same words.", emphasis="normal"), CONFIG)
    keyed = layout_scene(scene(caption="Same words.", emphasis="key"), CONFIG)
    assert (
        render_scene_frame("T", plain, CONFIG).tobytes()
        != render_scene_frame("T", keyed, CONFIG).tobytes()
    )


def test_emphasis_survives_layout():
    assert layout_scene(scene(emphasis="key"), CONFIG).emphasis == "key"


# --------------------------------------------------------------------------
# validation at the renderer boundary
# --------------------------------------------------------------------------

def test_an_invalid_lesson_is_refused_before_rendering():
    invalid = VisualLesson(
        title="", introduction="Fine.",
        scenes=[scene(scene_id="a"), scene(scene_id="b")],
    )
    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory) / "never.mp4"
        rejects(lambda: render_visual_lesson(invalid, target, config=TINY),
                VisualLessonInvalid, "title must not be empty")
        assert not target.exists()


def test_a_one_scene_lesson_is_refused():
    with tempfile.TemporaryDirectory() as directory:
        rejects(
            lambda: render_visual_lesson(
                lesson(scenes=[scene()]), Path(directory) / "x.mp4", config=TINY
            ),
            VisualLessonInvalid, "at least 2",
        )


def test_a_dangling_pointer_target_is_refused():
    built = lesson(scenes=[
        scene(scene_id="a", elements=[
            element(id="p", kind="pointer", value="mid", target_id="missing"),
        ]),
        scene(scene_id="b"),
    ])
    with tempfile.TemporaryDirectory() as directory:
        rejects(
            lambda: render_visual_lesson(
                built, Path(directory) / "x.mp4", config=TINY
            ),
            VisualLessonInvalid, "target_id 'missing'",
        )


# --------------------------------------------------------------------------
# output location and filenames
# --------------------------------------------------------------------------

def test_a_slug_keeps_only_safe_characters():
    assert re.fullmatch(r"[a-z0-9-]+", safe_slug("Binary Search: Part 2!"))


def test_a_slug_cannot_escape_its_directory():
    for hostile in ("../../etc/passwd", r"..\..\windows\system32",
                    "C:/Windows/evil", "a/b/c", "....//....//x"):
        slug = safe_slug(hostile)
        assert "/" not in slug and "\\" not in slug and ":" not in slug
        assert ".." not in slug, slug


def test_a_slug_that_survives_nothing_still_produces_a_name():
    assert safe_slug("!!!") == "lesson"
    assert safe_slug("") == "lesson"


def test_a_slug_is_length_limited():
    assert len(safe_slug("word " * 200)) <= 60


def test_the_default_output_path_stays_in_generated_videos():
    path = default_output_path(lesson(title="Binary Search"))
    assert path.parent.name == "generated_videos"
    assert path.suffix == ".mp4"
    assert path.name == "binary-search.mp4"


def test_the_default_output_path_is_deterministic():
    built = lesson(title="Binary Search")
    assert default_output_path(built) == default_output_path(built)


# --------------------------------------------------------------------------
# the one integration test that actually encodes
# --------------------------------------------------------------------------

def test_a_tiny_lesson_encodes_to_a_playable_mp4():
    """The only test that writes a file. Two scenes, 320x180, 6fps."""
    built = lesson(scenes=[
        scene(scene_id="a", caption="First.", narration="One.",
              elements=cells([1, 2])),
        scene(scene_id="b", caption="Second.", narration="Two.",
              elements=cells([1, 2], ["highlighted", "muted"])),
    ], title="Tiny Render Check")

    directory = Path(tempfile.mkdtemp())
    try:
        target = directory / "tiny.mp4"
        returned = render_visual_lesson(built, target, config=TINY)

        assert returned == str(target), "the path is returned"
        assert target.exists(), "the file exists"
        assert target.stat().st_size > 0, "the file is not empty"

        header = target.read_bytes()[:12]
        assert b"ftyp" in header, f"not an MP4 container: {header!r}"
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_the_renderer_creates_its_output_directory():
    built = lesson(scenes=[
        scene(scene_id="a", caption="A.", narration="A.", elements=cells([1])),
        scene(scene_id="b", caption="B.", narration="B.", elements=cells([1])),
    ])
    directory = Path(tempfile.mkdtemp())
    try:
        target = directory / "nested" / "deeper" / "out.mp4"
        render_visual_lesson(built, target, config=TINY)
        assert target.exists()
    finally:
        shutil.rmtree(directory, ignore_errors=True)


# --------------------------------------------------------------------------
# boundaries that must not have moved
# --------------------------------------------------------------------------

def test_the_orchestrator_holds_no_rendering_logic():
    """§28 — rendering is a service, not a step in the lesson pipeline."""
    source = (Path(video_renderer.__file__).parents[1]
              / "orchestration" / "orchestrator.py").read_text(encoding="utf-8")
    for banned in ("video_renderer", "render_visual_lesson", "mp4", "MP4"):
        assert banned not in source, f"orchestrator references {banned}"


def test_learn_does_not_generate_video():
    """§27 — a lesson request must not start an encode."""
    source = (Path(video_renderer.__file__).parents[2]
              / "main.py").read_text(encoding="utf-8")
    for banned in ("video_renderer", "render_visual_lesson", "generated_videos"):
        assert banned not in source, f"main.py references {banned}"


def test_the_visual_agent_knows_nothing_about_rendering():
    """§28 — the agent writes lessons; it has never heard of a video."""
    agent = (Path(video_renderer.__file__).parents[1]
             / "agents" / "visual_explanation.py")
    imports = imported_modules(agent)
    assert not any("video" in name for name in imports), imports
    assert "video" not in code_without_prose(agent).lower()


def test_the_layout_module_draws_nothing():
    """Geometry stays testable without an encoder installed."""
    imports = imported_modules(video_layout_module())
    for banned in ("PIL", "imageio", "imageio_ffmpeg", "subprocess", "os"):
        assert banned not in imports, f"video_layout imports {banned}"
    assert imports == {"dataclasses", "app.models.learning"}, imports


def test_the_frontend_is_untouched_by_this_phase():
    frontend = Path(video_renderer.__file__).parents[3] / "frontend" / "src"
    for path in frontend.rglob("*.ts*"):
        text = path.read_text(encoding="utf-8")
        assert "mp4" not in text.lower(), path.name
        assert "VisualLesson" not in text, path.name


# --------------------------------------------------------------------------
# the Gemini guard itself
# --------------------------------------------------------------------------

def test_the_gemini_guard_blocks_a_real_call():
    """§24 — structural, not an invalid key."""
    from no_gemini import RealGeminiCallForbidden, install
    from app.services import gemini

    install()
    try:
        gemini.generate_structured("prompt", dict)
    except RealGeminiCallForbidden as exc:
        assert "Real Gemini calls are forbidden during tests" in str(exc)
    else:
        raise AssertionError("a real Gemini call was not blocked")


def test_the_guard_also_blocks_an_agents_own_imported_reference():
    """Agents bind generate_structured at import; get_client catches them."""
    from no_gemini import RealGeminiCallForbidden, install
    from app.agents import visual_explanation

    from app.models.learning import ConceptAnalysis, LearningPlan

    install()
    try:
        visual_explanation.create_visual_lesson(
            ConceptAnalysis(
                concept="Binary Search", difficulty="beginner",
                prerequisites=[], subtopics=[],
                learning_objective="Understand it.",
            ),
            LearningPlan(steps=["one"], explanation_style="visual",
                         estimated_steps=1),
        )
    except RealGeminiCallForbidden:
        pass
    except Exception as exc:
        raise AssertionError(
            f"expected the guard to fire, got {type(exc).__name__}: {exc}"
        )
    else:
        raise AssertionError("a real Gemini call was not blocked")


if __name__ == "__main__":
    # Close the route to the live API before a single test runs.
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
