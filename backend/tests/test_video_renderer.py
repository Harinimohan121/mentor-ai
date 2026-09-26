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
    DRAW_ORDER,
    SUPPORTED_KINDS,
    UnsupportedElementKind,
    VideoRenderConfig,
    build_timeline,
    code_lines,
    diff_scenes,
    interpolate_placed,
    layout_array,
    layout_code,
    layout_group,
    layout_label,
    layout_lesson,
    layout_nodes,
    layout_pointer,
    layout_scene,
    layout_stack,
    lerp,
    lerp_box,
    scene_duration,
    total_duration,
)
from app.services.video_renderer import (
    RenderError,
    default_output_path,
    frame_count,
    interpolate_style,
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
            target_id=None, parent_id=None):
    return LessonElement(
        id=id, kind=kind, value=value, state=state,
        target_id=target_id, parent_id=parent_id,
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


def test_an_arrow_is_anchored_beneath_its_target():
    """Locally, not from a distant row — a long diagonal crosses things."""
    laid = layout_scene(scene(elements=[
        element(id="n1", kind="node", value="A"),
        element(id="to", kind="arrow", value="next", target_id="n1"),
    ]), CONFIG)
    placed = laid.by_id()
    arrow, target = placed["to"], placed["n1"]

    assert arrow.target_box == target.box
    assert arrow.box.center_x == target.box.center_x
    assert arrow.box.y > target.box.bottom
    # close underneath, not halfway down the stage
    assert arrow.box.y - target.box.bottom < 2 * CONFIG.attached_height + (
        2 * CONFIG.attachment_gap
    )


def test_an_arrow_does_not_cross_the_whole_stage():
    """The regression this replaced: a stack sat under the arrow's path."""
    laid = layout_scene(scene(elements=[
        element(id="n1", kind="node", value="A"),
        element(id="s1", kind="stack", value="push 1"),
        element(id="to", kind="arrow", value="next", target_id="n1"),
    ]), CONFIG)
    placed = laid.by_id()
    span = placed["to"].box.bottom - placed["n1"].box.y
    assert span < CONFIG.height // 3, (
        f"the arrow spans {span}px, which will cross other content"
    )


def test_an_annotated_band_reserves_room_beneath_itself():
    """An arrow on the nodes must not land on top of the stack below."""
    laid = layout_scene(scene(elements=[
        element(id="n1", kind="node", value="A"),
        element(id="s1", kind="stack", value="push 1"),
        element(id="to", kind="arrow", value="next", target_id="n1"),
    ]), CONFIG)
    placed = laid.by_id()
    assert placed["to"].box.bottom <= placed["s1"].box.y, (
        "the arrow overlaps the band below it"
    )


def test_an_unannotated_band_reserves_nothing():
    """The gap appears only where something actually hangs down."""
    with_arrow = layout_scene(scene(elements=[
        element(id="n1", kind="node", value="A"),
        element(id="s1", kind="stack", value="push 1"),
        element(id="to", kind="arrow", value="next", target_id="n1"),
    ]), CONFIG).by_id()
    without = layout_scene(scene(elements=[
        element(id="n1", kind="node", value="A"),
        element(id="s1", kind="stack", value="push 1"),
    ]), CONFIG).by_id()

    gap_with = with_arrow["s1"].box.y - with_arrow["n1"].box.bottom
    gap_without = without["s1"].box.y - without["n1"].box.bottom
    assert gap_with > gap_without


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

def test_every_kind_in_the_contract_is_now_supported():
    """Phase 2B closes the gap: the four deferred kinds now render."""
    from typing import get_args
    from app.models.learning import ElementKind

    assert SUPPORTED_KINDS == frozenset(get_args(ElementKind))
    for kind in ("group", "code", "stack", "node"):
        assert kind in SUPPORTED_KINDS


def test_each_supported_kind_lays_out():
    for kind in sorted(SUPPORTED_KINDS):
        elements = [element(id="anchor", value="4")]
        if kind != "array":
            attaches = kind in ("pointer", "label", "arrow")
            elements.append(
                element(id="subject", kind=kind, value="v",
                        target_id="anchor" if attaches else None)
            )
        laid = layout_scene(scene(elements=elements), CONFIG)
        assert len(laid.elements) == len(elements), kind


def unknown_kind_element(id="x", value="v"):
    """An element whose kind is outside the contract entirely.

    model_construct skips validation, which is the only way to build one:
    ElementKind is a closed Literal, so this cannot arrive from a lesson
    that parsed. It stands in for a future kind added to the contract
    before the renderer learns to draw it — the case the refusal exists
    for, now that all nine current kinds are implemented.
    """
    return LessonElement.model_construct(
        id=id, kind="hologram", value=value, state="default",
        parent_id=None, target_id=None,
    )


def test_a_kind_with_no_geometry_fails_loudly():
    """§19 — never a silently wrong picture."""
    rejects(
        lambda: layout_scene(scene(elements=[unknown_kind_element()]), CONFIG),
        UnsupportedElementKind, "cannot draw yet",
    )


def test_an_unsupported_kind_names_itself_and_the_alternatives():
    try:
        layout_scene(scene(elements=[unknown_kind_element()]), CONFIG)
    except UnsupportedElementKind as exc:
        message = str(exc)
        assert "'hologram'" in message
        assert "'array'" in message, "the error should say what IS supported"
    else:
        raise AssertionError("expected a refusal")


def test_a_kind_with_no_drawer_is_refused_at_the_dispatch_point_too():
    """Belt and braces: layout guards it, and so does the registry."""
    from app.services.video_renderer import DRAWERS, _draw_element

    assert set(DRAWERS) == set(SUPPORTED_KINDS), (
        "every kind layout accepts must have a drawer"
    )

    from PIL import Image, ImageDraw
    from app.services.video_layout import PlacedElement

    rogue = PlacedElement(id="x", kind="hologram", value="v", state="default",
                          box=Box(0, 0, 10, 10))
    canvas = ImageDraw.Draw(Image.new("RGBA", (40, 40)))
    rejects(lambda: _draw_element(canvas, rogue, CONFIG, 1.0),
            UnsupportedElementKind, "no drawer")


def test_an_unsupported_kind_is_caught_before_any_encoding():
    built = lesson(scenes=[
        scene(scene_id="s1"),
        scene(scene_id="s2", elements=[unknown_kind_element(id="n")]),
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


def test_main_does_no_rendering_of_its_own():
    """The HTTP layer serves videos; it never makes one.

    This used to assert that main.py had never heard of video at all,
    which held while rendering was not part of the product flow. It now
    serves finished files, so the check is narrower and the part that
    still matters: no rendering call, no frame loop, no encoder, and no
    filesystem path built by hand.
    """
    main_py = Path(video_renderer.__file__).parents[2] / "main.py"
    code = code_without_prose(main_py)
    for banned in ("render_visual_lesson", "iter_frames", "VideoRenderConfig",
                   "imageio", "ffmpeg", "Path(", "generated_videos"):
        assert banned not in code, f"main.py does rendering work: {banned}"

    # It reaches storage through the service, which is what keeps path
    # handling and traversal defence in one place.
    assert "video_storage.storage.resolve" in code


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


def test_the_frontend_never_builds_a_video_path_of_its_own():
    """The browser plays the URL it was given, and cannot name a file.

    This began life as "the frontend is untouched by this phase", which
    was true while rendering was purely a backend concern and stopped
    being true the moment the frontend gained a player. What it was
    really protecting survives intact and is worth keeping: the browser
    knows nothing about where videos live. It has no extension, no
    directory and no naming scheme, so it cannot ask for a file the
    storage layer did not publish — which is what keeps traversal
    defence in one place on the server.

    Test sources are excluded: a fixture URL is data about the contract,
    not the application assembling a path.
    """
    frontend = Path(video_renderer.__file__).parents[3] / "frontend" / "src"
    for path in frontend.rglob("*.ts*"):
        if "test" in path.parts or path.name.endswith(".test.ts"):
            continue
        text = path.read_text(encoding="utf-8")
        assert ".mp4" not in text.lower(), f"{path.name} names a video file"
        assert "generated_videos" not in text, f"{path.name} knows the store"

    api = frontend / "api" / "mentorApi.ts"
    player = frontend / "components" / "VideoLessonView.tsx"
    # One place joins the API's path to an origin, and the player only
    # ever hands it what the backend sent.
    assert "videoSrc" in api.read_text(encoding="utf-8")
    assert "videoSrc(video.video_url)" in player.read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# Phase 2B — the four new primitives
# --------------------------------------------------------------------------

def one_of(kind, **kwargs):
    """A scene holding a single element of `kind`, laid out."""
    return layout_scene(
        scene(elements=[element(id="subject", kind=kind, **kwargs)]), CONFIG
    ).by_id()["subject"]


def test_a_node_is_laid_out_as_a_circle():
    placed = one_of("node", value="10")
    assert placed.box.width == CONFIG.node_diameter
    assert placed.box.width == placed.box.height, "a circle, not a cell"


def test_nodes_form_a_centred_row():
    boxes = layout_nodes(3, CONFIG, top=200)
    assert len(boxes) == 3
    gaps = {boxes[i + 1].x - boxes[i].right for i in range(2)}
    assert gaps == {CONFIG.node_gap}
    assert abs(boxes[0].x - (CONFIG.width - boxes[-1].right)) <= 1


def test_a_node_may_link_to_another_node():
    laid = layout_scene(scene(elements=[
        element(id="n1", kind="node", value="A"),
        element(id="n2", kind="node", value="B", target_id="n1"),
    ]), CONFIG)
    assert laid.by_id()["n2"].target_box == laid.by_id()["n1"].box


def test_a_stack_piles_vertically_with_the_first_item_at_the_bottom():
    boxes = layout_stack(3, CONFIG, top=200)
    assert len(boxes) == 3
    assert boxes[0].y > boxes[1].y > boxes[2].y, "a stack grows upward"
    assert {b.x for b in boxes} == {boxes[0].x}, "one column"
    assert {b.width for b in boxes} == {CONFIG.stack_item_width}


def test_stack_items_do_not_overlap():
    boxes = sorted(layout_stack(4, CONFIG, top=200), key=lambda b: b.y)
    for upper, lower in zip(boxes, boxes[1:]):
        assert lower.y >= upper.bottom


def test_a_code_block_is_sized_by_its_line_count():
    one = layout_code("a = 1", CONFIG, top=100)
    three = layout_code("a = 1\nb = 2\nc = 3", CONFIG, top=100)
    assert three.height > one.height
    assert one.width == three.width, "width is fixed, height follows content"


def test_code_line_breaks_are_preserved():
    assert code_lines("a = 1\nb = 2", CONFIG) == ["a = 1", "b = 2"]
    assert code_lines("a\r\nb\rc", CONFIG) == ["a", "b", "c"]


def test_long_code_is_clipped_rather_than_raising():
    value = "\n".join(f"line {n}" for n in range(200))
    lines = code_lines(value, CONFIG)
    assert len(lines) == CONFIG.code_max_lines
    assert "more lines" in lines[-1], "the clip is visible, not silent"


def test_a_code_block_renders_without_a_monospace_font_installed():
    """The fallback chain must never leave code undrawable."""
    from app.services.video_renderer import _mono_font

    assert _mono_font(CONFIG.code_size) is not None
    placed = one_of("code", value="def f(n):\n    return n")
    assert render_scene_frame("T", layout_scene(scene(elements=[
        element(id="subject", kind="code", value="def f(n):\n    return n"),
    ]), CONFIG), CONFIG).size == (CONFIG.width, CONFIG.height)
    assert placed.box.height > 0


def test_a_group_is_sized_from_the_children_that_claim_it():
    laid = layout_scene(scene(elements=[
        element(id="range", kind="group", value="Search Range"),
        element(id="c1", value="4", parent_id="range"),
        element(id="c2", value="7", parent_id="range"),
    ]), CONFIG)
    placed = laid.by_id()
    group, c1, c2 = placed["range"], placed["c1"], placed["c2"]

    assert group.box.x < c1.box.x, "the group surrounds its children"
    assert group.box.right > c2.box.right
    assert group.box.y < c1.box.y
    assert group.box.bottom > c1.box.bottom


def test_a_group_ignores_elements_that_did_not_claim_it():
    laid = layout_scene(scene(elements=[
        element(id="range", kind="group", value="Range"),
        element(id="inside", value="4", parent_id="range"),
        element(id="outside", value="99"),
    ]), CONFIG)
    placed = laid.by_id()
    # The group hugs 'inside' only, so it cannot span the whole row.
    assert placed["range"].box.width < CONFIG.width - 2 * CONFIG.margin


def test_a_group_with_no_children_still_gets_a_box():
    """Valid: a lesson may name a region before anything is in it."""
    placed = one_of("group", value="Empty Region")
    assert placed.box.width > 0 and placed.box.height > 0


def test_groups_are_drawn_behind_and_annotations_in_front():
    assert DRAW_ORDER["group"] < DRAW_ORDER["array"]
    assert DRAW_ORDER["pointer"] > DRAW_ORDER["array"]
    assert DRAW_ORDER["label"] > DRAW_ORDER["node"]


def test_each_new_primitive_reaches_the_pixels():
    """Each one draws something different from an empty stage."""
    blank = render_scene_frame(
        "T", layout_scene(scene(elements=[element(id="a", value="1")]), CONFIG),
        CONFIG,
    ).tobytes()

    seen = {blank}
    for kind, value in (("node", "10"), ("stack", "30"),
                        ("code", "x = 1"), ("group", "Region")):
        frame = render_scene_frame("T", layout_scene(scene(elements=[
            element(id="a", value="1"),
            element(id="subject", kind=kind, value=value,
                    parent_id="a" if kind == "group" else None),
        ]), CONFIG), CONFIG).tobytes()
        assert frame not in seen, f"{kind} drew nothing distinguishable"
        seen.add(frame)


def test_a_scene_mixing_every_primitive_lays_out_and_renders():
    laid = layout_scene(scene(elements=[
        element(id="cell", kind="array", value="4"),
        element(id="n1", kind="node", value="A"),
        element(id="s1", kind="stack", value="push 30"),
        element(id="src", kind="code", value="mid = (lo + hi) // 2"),
        element(id="note", kind="text", value="A sentence of teaching."),
        element(id="ptr", kind="pointer", value="mid", target_id="cell"),
        element(id="lbl", kind="label", value="lo", target_id="n1"),
        element(id="arw", kind="arrow", value="to", target_id="n1"),
        element(id="grp", kind="group", value="Region"),
    ]), CONFIG)
    assert len(laid.elements) == 9
    frame = render_scene_frame("Everything", laid, CONFIG)
    assert frame.size == (CONFIG.width, CONFIG.height)


# --------------------------------------------------------------------------
# Phase 2C — persistent elements move
# --------------------------------------------------------------------------

def moving_lesson():
    """node_a shifts left because three more nodes join the row.

    Four rather than two, so the distance travelled is comfortably
    larger than a node's own radius. With a short hop the circle still
    overlaps where it began, and a test for "no ghost at the start"
    could not tell a move from a dissolve.
    """
    return lesson(scenes=[
        scene(scene_id="one", elements=[
            element(id="node_a", kind="node", value="A"),
        ]),
        scene(scene_id="two", elements=[
            element(id="node_a", kind="node", value="A"),
            element(id="node_b", kind="node", value="B"),
            element(id="node_c", kind="node", value="C"),
            element(id="node_d", kind="node", value="D"),
        ]),
    ])


def test_a_persistent_element_actually_changes_position():
    laid = layout_lesson(moving_lesson(), CONFIG)
    start = laid[0].by_id()["node_a"].box
    end = laid[1].by_id()["node_a"].box
    assert start.x != end.x, "the layout must genuinely move it"


def test_intermediate_geometry_lies_between_the_two_placements():
    laid = layout_lesson(moving_lesson(), CONFIG)
    start = laid[0].by_id()["node_a"]
    end = laid[1].by_id()["node_a"]

    midpoint = interpolate_placed(start, end, 0.5)
    low, high = sorted((start.box.x, end.box.x))
    assert low < midpoint.box.x < high, "halfway is between, not at an end"

    assert interpolate_placed(start, end, 0.0).box == start.box
    assert interpolate_placed(start, end, 1.0).box == end.box


def test_interpolation_is_monotonic_along_the_path():
    laid = layout_lesson(moving_lesson(), CONFIG)
    start, end = laid[0].by_id()["node_a"], laid[1].by_id()["node_a"]
    xs = [
        interpolate_placed(start, end, p / 10).box.x for p in range(11)
    ]
    assert xs == sorted(xs) or xs == sorted(xs, reverse=True), xs


def test_interpolation_is_clamped_and_deterministic():
    laid = layout_lesson(moving_lesson(), CONFIG)
    start, end = laid[0].by_id()["node_a"], laid[1].by_id()["node_a"]
    assert interpolate_placed(start, end, -3).box == start.box
    assert interpolate_placed(start, end, 9).box == end.box
    assert (
        interpolate_placed(start, end, 0.37).box
        == interpolate_placed(start, end, 0.37).box
    )


def test_a_moving_element_is_drawn_once_not_cross_dissolved():
    """The Phase 2C change, asserted against the Phase 2A behaviour.

    A cross-dissolve leaves a ghost at the old position throughout the
    transition. Movement does not: at the midpoint, the element is
    somewhere between, and BOTH endpoints are empty.
    """
    laid = layout_lesson(moving_lesson(), CONFIG)
    diff = diff_scenes(laid[0], laid[1])
    frame = render_transition_frame("T", laid[0], laid[1], diff, 0.5, CONFIG)

    start_box = laid[0].by_id()["node_a"].box
    end_box = laid[1].by_id()["node_a"].box
    mid_box = interpolate_placed(
        laid[0].by_id()["node_a"], laid[1].by_id()["node_a"], 0.5
    ).box

    background = frame.getpixel((4, CONFIG.height // 2))

    assert frame.getpixel((mid_box.center_x, mid_box.center_y)) != background, (
        "nothing was drawn at the interpolated position"
    )
    assert frame.getpixel((start_box.center_x, start_box.center_y)) == background, (
        "a ghost remains where the element started — this is a dissolve, "
        "not a move"
    )
    assert frame.getpixel((end_box.center_x, end_box.center_y)) == background, (
        "the element is already at its destination halfway through"
    )


def test_a_pointer_follows_when_it_retargets():
    built = lesson(scenes=[
        scene(scene_id="one", elements=cells([1, 2, 3]) + [
            element(id="mid", kind="pointer", value="mid", target_id="array_0"),
        ]),
        scene(scene_id="two", elements=cells([1, 2, 3]) + [
            element(id="mid", kind="pointer", value="mid", target_id="array_2"),
        ]),
    ])
    laid = layout_lesson(built, CONFIG)
    start, end = laid[0].by_id()["mid"], laid[1].by_id()["mid"]

    assert start.box.x != end.box.x, "the pointer moved to a new target"
    assert start.target_box != end.target_box

    middle = interpolate_placed(start, end, 0.5)
    low, high = sorted((start.box.x, end.box.x))
    assert low < middle.box.x < high
    assert middle.target_box is not None, "the aim is interpolated too"


def test_array_cells_move_when_the_row_resizes():
    built = lesson(scenes=[
        scene(scene_id="wide", elements=cells([1, 2, 3, 4, 5])),
        scene(scene_id="narrow", elements=cells([1, 2])),
    ])
    laid = layout_lesson(built, CONFIG)
    # The row re-centres, so a surviving cell shifts.
    assert laid[0].by_id()["array_0"].box.x != laid[1].by_id()["array_0"].box.x


def test_a_value_that_changes_swaps_once_rather_than_smearing():
    a = PlacedElementFor("counter", "0")
    b = PlacedElementFor("counter", "1")
    assert interpolate_placed(a, b, 0.2).value == "0"
    assert interpolate_placed(a, b, 0.8).value == "1"


def PlacedElementFor(identity, value):
    from app.services.video_layout import PlacedElement

    return PlacedElement(id=identity, kind="text", value=value,
                         state="default", box=Box(0, 0, 100, 40))


# --- state transitions ------------------------------------------------------

def test_a_state_change_is_interpolated_not_snapped():
    start = video_renderer.STATE_STYLES["default"]
    end = video_renderer.STATE_STYLES["highlighted"]
    middle = interpolate_style(start, end, 0.5)

    assert middle != start and middle != end
    for channel in range(3):
        low, high = sorted((start.border[channel], end.border[channel]))
        assert low <= middle.border[channel] <= high
    low, high = sorted((start.lift, end.lift))
    assert low <= middle.lift <= high


def test_style_interpolation_hits_both_endpoints_exactly():
    start = video_renderer.STATE_STYLES["muted"]
    end = video_renderer.STATE_STYLES["active"]
    assert interpolate_style(start, end, 0.0) == start
    assert interpolate_style(start, end, 1.0) == end


def test_style_interpolation_is_clamped():
    start = video_renderer.STATE_STYLES["default"]
    end = video_renderer.STATE_STYLES["muted"]
    assert interpolate_style(start, end, -2) == start
    assert interpolate_style(start, end, 5) == end


def test_a_persisting_element_changing_state_animates_its_treatment():
    built = lesson(scenes=[
        scene(scene_id="one", elements=cells([4], ["default"])),
        scene(scene_id="two", elements=cells([4], ["active"])),
    ])
    laid = layout_lesson(built, CONFIG)
    diff = diff_scenes(laid[0], laid[1])

    quarter = render_transition_frame(
        "T", laid[0], laid[1], diff, 0.25, CONFIG).tobytes()
    three_q = render_transition_frame(
        "T", laid[0], laid[1], diff, 0.75, CONFIG).tobytes()
    start = render_scene_frame("T", laid[0], CONFIG).tobytes()
    end = render_scene_frame("T", laid[1], CONFIG).tobytes()

    assert len({quarter, three_q, start, end}) == 4, (
        "the treatment should pass through intermediate stages"
    )


# --- entering and leaving still behave ---------------------------------------

def test_an_element_that_disappears_leaves():
    built = lesson(scenes=[
        scene(scene_id="both", elements=[
            element(id="A", value="1"), element(id="B", value="2"),
        ]),
        scene(scene_id="one", elements=[element(id="A", value="1")]),
    ])
    laid = layout_lesson(built, CONFIG)
    diff = diff_scenes(laid[0], laid[1])
    assert diff.leaving == ("B",)
    assert diff.persisting == ("A",)
    assert diff.entering == ()


def test_an_element_that_appears_enters():
    built = lesson(scenes=[
        scene(scene_id="one", elements=[element(id="A", value="1")]),
        scene(scene_id="both", elements=[
            element(id="A", value="1"), element(id="B", value="2"),
        ]),
    ])
    laid = layout_lesson(built, CONFIG)
    diff = diff_scenes(laid[0], laid[1])
    assert diff.entering == ("B",)
    assert diff.persisting == ("A",)
    assert diff.leaving == ()


def test_a_leaving_element_fades_rather_than_vanishing():
    built = lesson(scenes=[
        scene(scene_id="both", elements=[
            element(id="A", kind="node", value="1"),
            element(id="B", kind="node", value="2"),
        ]),
        scene(scene_id="one", elements=[
            element(id="A", kind="node", value="1"),
        ]),
    ])
    laid = layout_lesson(built, CONFIG)
    diff = diff_scenes(laid[0], laid[1])
    leaving_box = laid[0].by_id()["B"].box

    background = render_scene_frame("T", laid[1], CONFIG).getpixel(
        (leaving_box.center_x, leaving_box.center_y)
    )
    early = render_transition_frame("T", laid[0], laid[1], diff, 0.1, CONFIG)
    assert early.getpixel((leaving_box.center_x, leaving_box.center_y)) != background, (
        "a leaving element should still be visible early in the fade"
    )


def test_a_completed_transition_still_lands_exactly_on_the_next_scene():
    """The Phase 2A guarantee, re-checked now that elements move."""
    laid = layout_lesson(moving_lesson(), CONFIG)
    diff = diff_scenes(laid[0], laid[1])
    assert (
        render_transition_frame("T", laid[0], laid[1], diff, 1.0, CONFIG).tobytes()
        == render_scene_frame("T", laid[1], CONFIG).tobytes()
    )


def test_captions_hand_over_instead_of_superimposing():
    """Two centred sentences blended at half alpha are unreadable."""
    built = lesson(scenes=[
        scene(scene_id="one", caption="The first caption here.",
              narration="One."),
        scene(scene_id="two", caption="A different second caption.",
              narration="Two."),
    ])
    laid = layout_lesson(built, CONFIG)
    diff = diff_scenes(laid[0], laid[1])

    def caption_band(progress):
        frame = render_transition_frame(
            "T", laid[0], laid[1], diff, progress, CONFIG)
        return frame.crop((0, CONFIG.stage_bottom() + 4,
                           CONFIG.width, CONFIG.height))

    blank = caption_band(0.5)
    # At the handover point neither caption is drawn, so the band matches
    # a band with no text in it at all.
    empty = render_scene_frame("T", layout_scene(scene(
        scene_id="x", caption=" ", narration="n"), CONFIG), CONFIG).crop(
            (0, CONFIG.stage_bottom() + 4, CONFIG.width, CONFIG.height))
    assert blank.tobytes() == empty.tobytes(), (
        "both captions should be gone at the midpoint"
    )

    # And each is present on its own side of the handover.
    assert caption_band(0.1).tobytes() != empty.tobytes()
    assert caption_band(0.9).tobytes() != empty.tobytes()


def test_movement_frames_are_reproducible():
    laid = layout_lesson(moving_lesson(), CONFIG)
    diff = diff_scenes(laid[0], laid[1])
    first = [
        render_transition_frame("T", laid[0], laid[1], diff, p / 8, CONFIG).tobytes()
        for p in range(9)
    ]
    second = [
        render_transition_frame("T", laid[0], laid[1], diff, p / 8, CONFIG).tobytes()
        for p in range(9)
    ]
    assert first == second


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
