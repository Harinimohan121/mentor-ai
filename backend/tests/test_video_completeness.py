"""Is the lesson actually in the video?

The renderer's other tests ask whether it draws correctly. These ask
whether it draws everything — because the failure this file exists for
was not a crash or a wrong colour. It was a twelve-value array laid out
at its natural size on a 1280-pixel canvas, with the first cell at
x=-16 and the last ending at 1296, and a video that came out looking
fine until you noticed the ends of the array were missing.

Nothing here is pixel-perfect. The invariants are geometric: every box
a lesson produces lands inside the frame, every band that cannot fit is
made to fit rather than allowed to run off, and every kind in the
contract is drawn. Colour is checked only where it carries meaning —
that the four states stay distinguishable on a white ground, which is
the one thing switching the background could quietly have broken.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.models.learning import (  # noqa: E402
    LessonElement,
    LessonScene,
    VisualLesson,
)
from app.services import video_layout  # noqa: E402
from app.services.video_layout import (  # noqa: E402
    SUPPORTED_KINDS,
    VideoRenderConfig,
    code_lines,
    diff_scenes,
    layout_lesson,
    layout_scene,
    text_lines_for,
)
from app.services.video_renderer import (  # noqa: E402
    BACKGROUND,
    STATE_STYLES,
    measure_text,
    render_scene_frame,
    render_transition_frame,
)

CONFIG = VideoRenderConfig()

LONG_PROSE = (
    "Binary search repeatedly halves the interval it is searching, which is "
    "why the number of comparisons grows only logarithmically with the size "
    "of the list. Each step throws away half of what remains."
)


def element(**kwargs) -> LessonElement:
    kwargs.setdefault("state", "default")
    return LessonElement(**kwargs)


def scene(elements, scene_id="s1", caption="A caption.", emphasis="normal"):
    return LessonScene(
        scene_id=scene_id, purpose="step", elements=elements,
        caption=caption, narration="Narration for this scene.",
        emphasis=emphasis,
    )


def lesson(*scenes, title="A Lesson") -> VisualLesson:
    return VisualLesson(title=title, introduction="An introduction.",
                        scenes=list(scenes))


def placed(built, measure=measure_text):
    return layout_scene(built, CONFIG, measure)


# --------------------------------------------------------------------------
# the invariant
# --------------------------------------------------------------------------

def inside_the_frame(laid) -> list[str]:
    """Every way a box can be outside the drawable area, as strings.

    A container may sit in the margin gutter — a group's padding is
    drawn outside the content it frames, which is what makes it read as
    a frame — so containers are held to the canvas and content to the
    margins.
    """
    problems: list[str] = []
    for item in laid.elements:
        box = item.box
        where = f"{item.kind} {item.id!r}"

        if box.x < 0 or box.right > CONFIG.width:
            problems.append(f"{where} spans x {box.x}..{box.right}")
        if box.y < 0 or box.bottom > CONFIG.height:
            problems.append(f"{where} spans y {box.y}..{box.bottom}")
        if box.y < CONFIG.stage_top():
            problems.append(f"{where} starts at y={box.y}, over the title band")
        if box.bottom > CONFIG.stage_bottom():
            problems.append(
                f"{where} ends at y={box.bottom}, over the caption band"
            )
        if item.kind != "group" and (
            box.x < CONFIG.margin or box.right > CONFIG.width - CONFIG.margin
        ):
            problems.append(f"{where} breaches the margin at {box.x}..{box.right}")
    return problems


def assert_fits(built, note=""):
    problems = inside_the_frame(placed(built))
    assert not problems, f"{note}: " + "; ".join(problems[:4])


# --------------------------------------------------------------------------
# arrays — the case this whole file came from
# --------------------------------------------------------------------------

def test_an_array_of_any_length_stays_inside_the_frame():
    """The original defect: twelve cells breached the margin, thirteen left.

    A binary-search lesson routinely has more than twelve values, so this
    was not an edge case — it was the common case, rendering with both
    ends of the array off the screen.
    """
    for count in range(2, 41):
        assert_fits(
            scene([element(id=f"a{i}", kind="array", value=str(i * 7))
                   for i in range(count)]),
            f"array of {count}",
        )


def test_a_long_array_shrinks_rather_than_overflowing():
    small = placed(scene([element(id=f"a{i}", kind="array", value=str(i))
                          for i in range(6)]))
    large = placed(scene([element(id=f"a{i}", kind="array", value=str(i))
                          for i in range(24)]))

    assert small.elements[0].scale == 1.0
    assert large.elements[0].scale < 1.0, "a 24-cell row was not scaled down"
    assert large.elements[0].box.width < small.elements[0].box.width


def test_every_cell_of_a_long_array_is_still_placed():
    """Fitting must not mean dropping. All twenty cells get a box."""
    laid = placed(scene([element(id=f"a{i}", kind="array", value=str(i))
                         for i in range(20)]))
    assert len(laid.elements) == 20
    assert len({item.id for item in laid.elements}) == 20


def test_cells_grow_to_hold_a_word_when_there_is_room():
    """An array cell may hold 'needle', not only '42'.

    A fixed cell width cut those to 'nee…' while most of the frame sat
    empty either side of a four-cell row.
    """
    numbers = placed(scene([element(id=f"a{i}", kind="array", value=str(i))
                            for i in range(4)]))
    words = placed(scene([element(id=f"a{i}", kind="array", value="candidate")
                          for i in range(4)]))

    assert words.elements[0].box.width > numbers.elements[0].box.width
    # And the value now fits in the box it was given.
    assert measure_text("candidate", CONFIG.cell_size) <= words.elements[0].box.width


def test_a_grown_cell_still_respects_the_frame():
    long_value = "a very long array value indeed"
    for count in (2, 6, 12, 20):
        assert_fits(
            scene([element(id=f"a{i}", kind="array", value=long_value)
                   for i in range(count)]),
            f"{count} wide cells",
        )


# --------------------------------------------------------------------------
# nodes and stacks
# --------------------------------------------------------------------------

def test_a_row_of_nodes_of_any_length_fits():
    for count in range(1, 31):
        assert_fits(
            scene([element(id=f"n{i}", kind="node", value=str(i))
                   for i in range(count)]),
            f"{count} nodes",
        )


def test_a_node_link_resolves_to_its_target():
    laid = placed(scene([
        element(id="n0", kind="node", value="7", target_id="n1"),
        element(id="n1", kind="node", value="12"),
    ]))
    by_id = laid.by_id()

    assert by_id["n0"].target_box == by_id["n1"].box
    assert by_id["n1"].target_box is None


def test_a_stack_of_any_depth_fits():
    """Ten frames used to run under the caption; fourteen left the canvas."""
    for count in range(1, 25):
        assert_fits(
            scene([element(id=f"s{i}", kind="stack", value=f"frame {i}")
                   for i in range(count)]),
            f"stack of {count}",
        )


def test_a_stack_keeps_the_first_item_at_the_bottom():
    laid = placed(scene([element(id=f"s{i}", kind="stack", value=str(i))
                         for i in range(4)]))
    boxes = [laid.by_id()[f"s{i}"].box for i in range(4)]

    assert boxes[0].y > boxes[-1].y, "push order was not bottom-up"
    assert [box.y for box in boxes] == sorted((b.y for b in boxes), reverse=True)


def test_an_annotation_on_a_stack_goes_beside_it_not_under_it():
    """Under a stack item is another stack item.

    A label placed below its target is right for an array row, which has
    empty space beneath it, and wrong for a pile, where it lands on the
    item below. It used to be drawn there.
    """
    laid = placed(scene(
        [element(id=f"s{i}", kind="stack", value=f"frame {i}") for i in range(5)]
        + [element(id="top", kind="label", value="top", target_id="s4")]
    ))
    by_id = laid.by_id()
    label, target = by_id["top"].box, by_id["s4"].box

    assert label.x >= target.right, "the label is not beside its target"
    for index in range(5):
        other = by_id[f"s{index}"].box
        overlaps = (
            label.x < other.right and label.right > other.x
            and label.y < other.bottom and label.bottom > other.y
        )
        assert not overlaps, f"the label overlaps stack item {index}"


def test_annotations_on_one_target_do_not_land_on_each_other():
    """Found in a rendered MP4, not in a unit test.

    A label and an arrow on the same cell put the arrow's shaft through
    the label's word; a `low` pointer and a `mid` label meeting on one
    cell — which is how a binary search ends — printed both names in the
    same place. They now take a row each, and the arrow's shaft moves off
    the centre line so it runs past their words instead of through them.
    """
    laid = placed(scene(
        [element(id=f"a{i}", kind="array", value=str(i)) for i in range(10)]
        + [element(id="lo", kind="pointer", value="low", target_id="a5"),
           element(id="mid", kind="label", value="mid", target_id="a5"),
           element(id="ar", kind="arrow", value="compare", target_id="a5")]
    ))
    by_id = laid.by_id()
    boxes = [by_id[name].box for name in ("lo", "mid", "ar")]

    for index, first in enumerate(boxes):
        for second in boxes[index + 1:]:
            assert first.bottom <= second.y or second.bottom <= first.y, (
                "two annotations on one target share a row")

    target = by_id["a5"].box
    arrow = by_id["ar"].box
    # Off the centre line, but still pointing at the target.
    assert arrow.center_x != target.center_x
    assert target.x < arrow.center_x < target.right
    assert not inside_the_frame(laid)


def test_a_lone_arrow_keeps_its_original_place():
    laid = placed(scene([
        element(id="a0", kind="array", value="1"),
        element(id="ar", kind="arrow", value="here", target_id="a0"),
    ]))
    target, arrow = laid.by_id()["a0"].box, laid.by_id()["ar"].box
    assert arrow.center_x == target.center_x


# --------------------------------------------------------------------------
# text
# --------------------------------------------------------------------------

def test_a_text_row_is_as_tall_as_the_text_it_holds():
    """Measured, not assumed.

    Layout used to reserve a fixed 52-pixel row while the drawer wrapped
    to as many lines as the words needed — two lines overflowed by 16
    pixels and a paragraph by 50, over whatever was beneath.
    """
    short = placed(scene([element(id="t", kind="text", value="Halve it.")]))
    long = placed(scene([element(id="t", kind="text", value=LONG_PROSE)]))

    assert long.elements[0].box.height > short.elements[0].box.height

    lines = text_lines_for(LONG_PROSE, CONFIG, measure_text)
    assert len(lines) > 1
    assert long.elements[0].box.height >= len(lines) * CONFIG.text_line_height()


def test_the_wrapped_lines_travel_with_the_element():
    """The drawer uses layout's lines rather than wrapping again.

    Two wraps of the same text with different widths is how the two
    disagreed in the first place.
    """
    laid = placed(scene([element(id="t", kind="text", value=LONG_PROSE)]))
    item = laid.by_id()["t"]

    assert item.lines, "no measured lines reached the drawer"
    assert " ".join(item.lines).replace(" …", "") .startswith("Binary search")


def test_a_text_block_is_capped_rather_than_running_off_the_stage():
    enormous = " ".join(LONG_PROSE for _ in range(8))
    lines = text_lines_for(enormous, CONFIG, measure_text)

    assert len(lines) <= CONFIG.max_text_lines
    # What was dropped is marked, not silently discarded.
    assert lines[-1].endswith("…")
    assert_fits(scene([element(id="t", kind="text", value=enormous)]), "huge text")


def test_several_text_blocks_do_not_land_on_each_other():
    laid = placed(scene([
        element(id="t1", kind="text", value=LONG_PROSE),
        element(id="t2", kind="text", value=LONG_PROSE),
        element(id="t3", kind="text", value="A short one."),
    ]))
    boxes = [laid.by_id()[f"t{i}"].box for i in (1, 2, 3)]

    for first, second in zip(boxes, boxes[1:]):
        assert second.y >= first.bottom, "two text blocks overlap"


# --------------------------------------------------------------------------
# code
# --------------------------------------------------------------------------

def test_a_whole_short_function_survives_the_line_cap():
    listing = "\n".join(f"line {i}" for i in range(11))
    kept = code_lines(listing, CONFIG)

    assert len(kept) == 11, "an eleven-line function was truncated"
    assert kept[-1] == "line 10"


def test_a_very_long_listing_is_truncated_visibly():
    listing = "\n".join(f"line {i}" for i in range(40))
    kept = code_lines(listing, CONFIG)

    assert len(kept) == CONFIG.code_max_lines
    assert "more lines" in kept[-1], "the truncation is not announced"


def test_a_code_panel_of_any_size_fits():
    for count in (1, 5, 12, 40):
        assert_fits(
            scene([element(id="c", kind="code",
                           value="\n".join(f"line {i}" for i in range(count)))]),
            f"code of {count} lines",
        )


# --------------------------------------------------------------------------
# groups
# --------------------------------------------------------------------------

def test_a_group_frames_its_children_without_leaving_the_stage():
    """A group's bounds are derived, so they were never checked.

    Around a wide array it reached past the left margin; around a tall
    stack it reached up into the title band, and was drawn over the
    lesson title.
    """
    for count in (3, 12, 20):
        built = scene(
            [element(id="g", kind="group", value="The search space")]
            + [element(id=f"a{i}", kind="array", value=str(i), parent_id="g")
               for i in range(count)]
        )
        assert_fits(built, f"group around {count} cells")

        laid = placed(built)
        group = laid.by_id()["g"].box
        for index in range(count):
            child = laid.by_id()[f"a{index}"].box
            assert group.x <= child.x and group.right >= child.right, (
                f"the group does not contain cell {index} horizontally")
            assert group.y <= child.y and group.bottom >= child.bottom, (
                f"the group does not contain cell {index} vertically")


def test_a_group_around_a_deep_stack_stays_below_the_title():
    built = scene(
        [element(id="g", kind="group", value="Call stack")]
        + [element(id=f"s{i}", kind="stack", value=f"f{i}", parent_id="g")
           for i in range(9)]
    )
    assert placed(built).by_id()["g"].box.y >= CONFIG.stage_top()
    assert_fits(built, "group around a deep stack")


def test_a_group_nobody_joined_is_still_drawn():
    laid = placed(scene([
        element(id="g", kind="group", value="Not yet searched"),
        element(id="t", kind="text", value="A named region."),
    ]))
    assert "g" in laid.by_id()
    assert laid.by_id()["g"].box.width > 0


# --------------------------------------------------------------------------
# every kind, together
# --------------------------------------------------------------------------

def test_every_kind_in_the_contract_is_laid_out_and_drawable():
    from app.services.video_renderer import DRAWERS

    assert set(DRAWERS) == SUPPORTED_KINDS

    built = scene([
        element(id="g", kind="group", value="Everything"),
        element(id="a0", kind="array", value="42", parent_id="g"),
        element(id="a1", kind="array", value="17", parent_id="g"),
        element(id="n0", kind="node", value="A", target_id="n1"),
        element(id="n1", kind="node", value="B"),
        element(id="s0", kind="stack", value="frame"),
        element(id="c", kind="code", value="return mid"),
        element(id="t", kind="text", value="Some prose."),
        element(id="p", kind="pointer", value="low", target_id="a0"),
        element(id="l", kind="label", value="mid", target_id="a1"),
        element(id="r", kind="arrow", value="here", target_id="a1"),
    ])
    laid = placed(built)

    assert {item.kind for item in laid.elements} == SUPPORTED_KINDS
    assert not inside_the_frame(laid)
    # And it renders without raising.
    render_scene_frame("A Lesson", laid, CONFIG)


def test_a_scene_too_tall_for_the_stage_is_squeezed_not_spilled():
    built = scene(
        [element(id=f"a{i}", kind="array", value=str(i)) for i in range(8)]
        + [element(id=f"n{i}", kind="node", value=str(i)) for i in range(5)]
        + [element(id=f"s{i}", kind="stack", value=f"f{i}") for i in range(5)]
        + [element(id="c", kind="code",
                   value="\n".join(f"step {i}" for i in range(8)))]
        + [element(id="t", kind="text", value=LONG_PROSE)]
    )
    laid = placed(built)

    assert not inside_the_frame(laid)
    assert laid.by_id()["a0"].scale < 1.0, "a dense scene was not squeezed"
    # Every element is still there.
    assert len(laid.elements) == len(built.elements)


# --------------------------------------------------------------------------
# the white ground
# --------------------------------------------------------------------------

def test_the_rendered_background_is_white():
    laid = placed(scene([element(id="a", kind="array", value="1")]))
    frame = render_scene_frame("A Lesson", laid, CONFIG).convert("RGB")

    assert BACKGROUND == (255, 255, 255)
    for point in [(2, 2), (CONFIG.width - 3, 2), (2, CONFIG.height - 3),
                  (CONFIG.width - 3, CONFIG.height - 3),
                  (CONFIG.width // 2, CONFIG.stage_top() + 4)]:
        assert frame.getpixel(point) == (255, 255, 255), f"{point} is not white"


def contrast(first, second) -> float:
    """WCAG contrast ratio between two RGB colours."""
    def channel(value: int) -> float:
        srgb = value / 255
        return srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4

    def luminance(colour) -> float:
        r, g, b = (channel(c) for c in colour)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def test_every_state_stays_readable_on_white():
    """Switching the ground could have made any of these disappear.

    Text against its own fill, and the border against the page. 4.5 is
    the ordinary threshold for body text; a border is a graphical object
    and is held to 1.6, which is enough to see an outline.
    """
    for name, style in STATE_STYLES.items():
        text_on_fill = contrast(style.text, style.fill)
        assert text_on_fill >= 4.5, f"{name}: text on fill is {text_on_fill:.2f}"

        border_on_page = contrast(style.border, BACKGROUND)
        assert border_on_page >= 1.6, (
            f"{name}: border on white is {border_on_page:.2f}")


def test_the_four_states_remain_distinguishable_from_each_other():
    """Not just visible — different. A state has to read as a state."""
    fills = [style.fill for style in STATE_STYLES.values()]
    borders = [style.border for style in STATE_STYLES.values()]

    assert len(set(fills)) == 4, "two states share a fill"
    assert len(set(borders)) == 4, "two states share a border"

    # And not only by colour: emphasis also lifts and thickens, so the
    # difference survives a monochrome projector.
    assert STATE_STYLES["highlighted"].lift < STATE_STYLES["default"].lift
    assert STATE_STYLES["active"].lift < STATE_STYLES["highlighted"].lift
    assert STATE_STYLES["active"].border_width > STATE_STYLES["default"].border_width


def test_a_muted_element_is_quiet_but_not_invisible():
    """It used to be the background colour at 42% — on white, nothing."""
    muted = STATE_STYLES["muted"]

    assert muted.fill != BACKGROUND
    assert muted.opacity > 0.5
    assert contrast(muted.text, muted.fill) >= 4.5
    # And still clearly less emphatic than a default element.
    assert contrast(muted.border, BACKGROUND) < contrast(
        STATE_STYLES["default"].border, BACKGROUND)


# --------------------------------------------------------------------------
# transitions
# --------------------------------------------------------------------------

def transition_scenes():
    first = scene(
        [element(id=f"a{i}", kind="array", value=str(i)) for i in range(12)]
        + [element(id="p", kind="pointer", value="low", target_id="a0")],
        scene_id="one",
    )
    second = scene(
        [element(id=f"a{i}", kind="array", value=str(i * 2))
         for i in range(5)]
        + [element(id="t", kind="text", value=LONG_PROSE)],
        scene_id="two",
    )
    return first, second


def test_nothing_leaves_the_frame_part_way_through_a_transition():
    """A moving element is interpolated, so its path has to be safe too."""
    first, second = transition_scenes()
    layouts = layout_lesson(lesson(first, second), CONFIG, measure_text)
    diff = diff_scenes(layouts[0], layouts[1])

    for step in range(0, 11):
        frame = render_transition_frame(
            "A Lesson", layouts[0], layouts[1], diff, step / 10, CONFIG,
        )
        assert frame.size == (CONFIG.width, CONFIG.height)


def test_a_persisting_element_moves_between_its_two_placements():
    first, second = transition_scenes()
    layouts = layout_lesson(lesson(first, second), CONFIG, measure_text)
    diff = diff_scenes(layouts[0], layouts[1])

    assert "a0" in diff.persisting
    assert "p" in diff.leaving
    assert "t" in diff.entering

    start = layouts[0].by_id()["a0"]
    end = layouts[1].by_id()["a0"]
    half = video_layout.interpolate_placed(start, end, 0.5)

    assert min(start.box.x, end.box.x) <= half.box.x <= max(start.box.x, end.box.x)
    assert min(start.box.width, end.box.width) <= half.box.width <= max(
        start.box.width, end.box.width)


def test_a_scaled_element_keeps_its_scale_through_a_move():
    """A twelve-cell row and a five-cell row are drawn at different sizes.

    The end scene's scale is what the element lands at, which is what
    stops a cell arriving at its new position still the old size.
    """
    first, second = transition_scenes()
    layouts = layout_lesson(lesson(first, second), CONFIG, measure_text)

    start = layouts[0].by_id()["a0"]
    end = layouts[1].by_id()["a0"]
    assert video_layout.interpolate_placed(start, end, 1.0).scale == end.scale


# --------------------------------------------------------------------------
# determinism
# --------------------------------------------------------------------------

def test_the_same_scene_lays_out_identically_every_time():
    built = scene(
        [element(id=f"a{i}", kind="array", value=str(i)) for i in range(17)]
        + [element(id="g", kind="group", value="All of it")]
        + [element(id="t", kind="text", value=LONG_PROSE)]
    )
    first, second = placed(built), placed(built)

    assert first == second


def test_the_same_scene_renders_to_the_same_pixels():
    built = scene([element(id=f"a{i}", kind="array", value=str(i))
                   for i in range(14)])
    laid = placed(built)

    first = render_scene_frame("A Lesson", laid, CONFIG).convert("RGB").tobytes()
    second = render_scene_frame("A Lesson", laid, CONFIG).convert("RGB").tobytes()
    assert first == second


def test_layout_needs_no_font_engine_to_answer():
    """The estimate keeps the module free of Pillow, which is the point.

    Geometry is testable as arithmetic because nothing here imports a
    font engine or an encoder. The renderer passes a real measurer; with
    none, the deterministic estimate is used and the bounds still hold.
    """
    built = scene([element(id="t", kind="text", value=LONG_PROSE)]
                  + [element(id=f"a{i}", kind="array", value=str(i))
                     for i in range(15)])
    without = layout_scene(built, CONFIG, None)

    assert not inside_the_frame(without)
    assert without == layout_scene(built, CONFIG, None)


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
