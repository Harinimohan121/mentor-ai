"""Is everything where it looks like it should be?

Written against the defects found in a real Gemini binary-search video,
not against an idealised fixture. That lesson showed:

  pointer names at two different heights in one row — 'mid' ten pixels
  above 'low' in one scene, the other way round in the next — because a
  pointer took the lift of its own state while its tick stayed put

  'low, high, mid' cut to 'low, hig…', because a pointer's name was
  fitted to one line the width of a single cell

and inspecting the same geometry turned up three more:

  a group around an array ended 22 pixels under the cells, so its
  outline ran through the pointer names hanging there

  an arrow sharing a cell with a wrapped pointer ran its shaft through
  the pointer's words

  the array moved 53 pixels between scenes, only because one scene's
  pointer name wrapped; and during a transition, a shrunk row was drawn
  at full size and snapped back at the end

`fixtures/binary_search_reconstructed.json` rebuilds that lesson — its
title, values, pointer names, states and captions — from frames of the
real video, since the original JSON was not kept. It is labelled as a
reconstruction because that is what it is.
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.models.learning import LessonElement, LessonScene, VisualLesson  # noqa: E402
from app.services.video_layout import (  # noqa: E402
    VideoRenderConfig,
    arrow_channel,
    diff_scenes,
    interpolate_placed,
    layout_lesson,
    layout_scene,
)
from app.services.video_renderer import (  # noqa: E402
    ANNOTATION_KINDS,
    BACKGROUND,
    measure_text,
    render_scene_frame,
    render_transition_frame,
)

CONFIG = VideoRenderConfig()
FIXTURE = Path(__file__).parent / "fixtures" / "binary_search_reconstructed.json"


def real_lesson() -> VisualLesson:
    return VisualLesson.model_validate(json.loads(FIXTURE.read_text(encoding="utf-8")))


def laid_real():
    return layout_lesson(real_lesson(), CONFIG, measure_text)


def element(**kwargs) -> LessonElement:
    kwargs.setdefault("state", "default")
    return LessonElement(**kwargs)


def scene(elements, caption="A caption."):
    return LessonScene(scene_id="s", purpose="step", elements=elements,
                       caption=caption, narration="Narration.")


def cells(values, states=None, parent=None):
    states = states or {}
    return [
        element(id=f"c{i}", kind="array", value=str(v), state=states.get(i, "default"),
                **({"parent_id": parent} if parent else {}))
        for i, v in enumerate(values)
    ]


def lay(elements):
    return layout_scene(scene(elements), CONFIG, measure_text)


def ink_rows(image, box, background=BACKGROUND):
    """The rows inside `box` that contain anything other than background."""
    rgb = image.convert("RGB")
    rows = []
    for y in range(max(0, box.y), min(rgb.height, box.bottom)):
        for x in range(max(0, box.x), min(rgb.width, box.right)):
            if rgb.getpixel((x, y)) != background:
                rows.append(y)
                break
    return rows


def text_width(line, element):
    size = max(10, round(CONFIG.attached_size * element.scale))
    return measure_text(line, size)


# --------------------------------------------------------------------------
# 1, 5  pointers sit on their cells, and a row of them shares one baseline
# --------------------------------------------------------------------------

def test_every_pointer_is_centred_on_its_cell():
    for laid in laid_real():
        for placed in laid.elements:
            if placed.kind == "pointer":
                assert placed.box.center_x == placed.target_box.center_x, (
                    laid.scene_id, placed.id, placed.box, placed.target_box)


def test_pointers_in_one_row_share_a_baseline_whatever_their_state():
    """The real defect: 'mid' (active) drew ten pixels above 'low'."""
    for laid in laid_real():
        first_row = [
            p for p in laid.elements
            if p.kind == "pointer" and p.box.y == p.target_box.bottom + CONFIG.attachment_gap
        ]
        assert len({p.box.y for p in first_row}) <= 1, laid.scene_id


def test_a_pointers_own_state_does_not_move_its_name():
    """Pixels, not geometry: the same pointer drawn active and default."""
    def drawn(state):
        laid = lay(cells([3, 7, 11]) + [
            element(id="p", kind="pointer", value="mid", state=state, target_id="c1")])
        frame = render_scene_frame("T", laid, CONFIG)
        return ink_rows(frame, laid.by_id()["p"].box)

    assert drawn("active") == drawn("default") == drawn("highlighted")


def test_annotations_are_never_lifted():
    assert ANNOTATION_KINDS == {"pointer", "label", "arrow"}


# --------------------------------------------------------------------------
# 2  several pointers on one cell
# --------------------------------------------------------------------------

def test_several_pointers_on_one_cell_stack_without_overlapping():
    laid = lay(cells([3, 7, 11, 19]) + [
        element(id="lo", kind="pointer", value="low", target_id="c2"),
        element(id="mid", kind="pointer", value="mid", target_id="c2"),
        element(id="hi", kind="pointer", value="high", target_id="c2"),
    ])
    boxes = [laid.by_id()[i].box for i in ("lo", "mid", "hi")]
    for upper, lower in zip(boxes, boxes[1:]):
        assert upper.bottom <= lower.y, (upper, lower)
        assert upper.center_x == lower.center_x


# --------------------------------------------------------------------------
# 3, 4  names wrap instead of being cut
# --------------------------------------------------------------------------

def boxed_in(target, value, kind="pointer"):
    """A name on `target` whose neighbours both carry names too.

    The width it may use is then one cell pitch: the case where it must
    wrap. With free neighbours it would spread onto one line instead.
    """
    index = int(target[1:])
    return lay(cells([3, 7, 11, 19, 23]) + [
        element(id="p", kind=kind, value=value, target_id=target),
        element(id="left", kind="pointer", value="a", target_id=f"c{index - 1}"),
        element(id="right", kind="pointer", value="b", target_id=f"c{index + 1}"),
    ])


def test_low_high_mid_is_wrapped_not_truncated():
    # Boxed in by named neighbours, so it has one pitch and must wrap.
    laid = boxed_in("c2", "low, high, mid")
    pointer = laid.by_id()["p"]
    assert " ".join(pointer.lines) == "low, high, mid", pointer.lines
    assert len(pointer.lines) >= 2
    assert all("…" not in line for line in pointer.lines)
    for line in pointer.lines:
        assert text_width(line, pointer) <= pointer.box.width, line


def test_the_real_lessons_merged_pointer_keeps_every_word():
    final = laid_real()[-1]
    pointer = final.by_id()["low"]
    assert " ".join(pointer.lines) == "low, high, mid"


def test_a_long_name_is_wrapped_to_a_few_lines_and_marked_if_cut():
    value = "the element we are comparing against the target on this pass"
    laid = boxed_in("c2", value)
    pointer = laid.by_id()["p"]
    assert len(pointer.lines) <= CONFIG.max_annotation_lines
    assert pointer.lines[-1].endswith("…"), "a cut was not marked"
    for line in pointer.lines[:-1]:
        assert text_width(line, pointer) <= pointer.box.width


def test_a_name_with_room_beside_it_stays_on_one_line():
    """Wrapping is for when there is no room, not by default."""
    laid = lay(cells([3, 7, 11, 19, 23]) + [
        element(id="p", kind="pointer", value="low, high, mid", target_id="c2")])
    pointer = laid.by_id()["p"]
    assert pointer.lines == ("low, high, mid",)
    assert pointer.box.center_x == pointer.target_box.center_x
    assert text_width(pointer.lines[0], pointer) <= pointer.box.width


def test_a_long_name_with_room_uses_it_instead_of_being_cut():
    value = "the element we compare against on this pass"
    laid = lay(cells(list(range(9))) + [
        element(id="p", kind="label", value=value, target_id="c4")])
    label = laid.by_id()["p"]
    assert " ".join(label.lines) == value and all("…" not in l for l in label.lines)
    assert label.box.width <= CONFIG.max_annotation_width


def test_a_wrapped_name_is_actually_drawn_on_every_line():
    laid = boxed_in("c2", "low, high, mid")
    pointer = laid.by_id()["p"]
    rows = ink_rows(render_scene_frame("T", laid, CONFIG), pointer.box)
    # Ink spans more than one line's height: the second line is there.
    assert max(rows) - min(rows) > CONFIG.attached_line_height, (min(rows), max(rows))


def test_a_wrapped_pointer_pushes_the_next_annotation_down():
    laid = lay(cells([3, 7, 11]) + [
        element(id="p", kind="pointer", value="low, high, mid", target_id="c1"),
        element(id="q", kind="label", value="i = 1", target_id="c1"),
    ])
    p, q = laid.by_id()["p"], laid.by_id()["q"]
    assert p.box.bottom <= q.box.y, (p.box, q.box)


def test_neighbouring_names_never_overlap():
    laid = lay(cells([3, 7, 11, 19, 23]) + [
        element(id=f"p{i}", kind="pointer", value="left half", target_id=f"c{i}")
        for i in range(5)
    ])
    boxes = sorted((laid.by_id()[f"p{i}"].box for i in range(5)), key=lambda b: b.x)
    for left, right in zip(boxes, boxes[1:]):
        assert left.right <= right.x, (left, right)


# --------------------------------------------------------------------------
# 6  text sits in the middle of the space it was given
# --------------------------------------------------------------------------

def test_text_is_drawn_centred_in_its_reserved_row():
    # Capitals and digits only: a descender would pull the ink's midpoint
    # down without the line being any less centred.
    laid = lay(cells([3, 7]) + [element(id="t", kind="text", value="TARGET = 23")])
    text = laid.by_id()["t"]
    rows = ink_rows(render_scene_frame("T", laid, CONFIG), text.box)
    middle = (min(rows) + max(rows)) / 2
    assert abs(middle - text.box.center_y) <= 2, (middle, text.box)


def test_wrapped_text_stays_inside_its_row():
    value = " ".join(["An explanation that goes on for a while."] * 4)
    laid = lay([element(id="t", kind="text", value=value)])
    text = laid.by_id()["t"]
    rows = ink_rows(render_scene_frame("T", laid, CONFIG), text.box)
    assert min(rows) >= text.box.y and max(rows) < text.box.bottom
    assert len(text.lines) > 1


# --------------------------------------------------------------------------
# 7  groups frame what belongs to them
# --------------------------------------------------------------------------

def test_a_group_frames_its_members_and_what_points_at_them():
    """The real defect: the outline ran through the pointer names."""
    for laid in laid_real():
        placed = laid.by_id()
        if "range" not in placed:
            continue
        group = placed["range"].box
        for p in laid.elements:
            if p.kind == "pointer" and p.target_box is not None:
                members = [e for e in laid.elements if e.kind == "array"
                           and e.box == p.target_box]
                inside = members and group.x <= members[0].box.x \
                    and members[0].box.right <= group.right
                if inside:
                    assert group.y <= p.box.y and p.box.bottom <= group.bottom, (
                        laid.scene_id, p.id, p.box, group)


def test_a_group_never_leaves_the_stage():
    laid = lay([element(id="g", kind="group", value="Everything")] +
               cells(list(range(24)), parent="g"))
    group = laid.by_id()["g"].box
    assert group.y >= CONFIG.stage_top() and group.bottom <= CONFIG.stage_bottom()
    assert group.x >= 0 and group.right <= CONFIG.width


# --------------------------------------------------------------------------
# 8, 13  nothing reaches the caption, nothing leaves the frame
# --------------------------------------------------------------------------

def test_no_content_reaches_the_caption_band():
    for laid in laid_real():
        for placed in laid.elements:
            assert placed.box.bottom <= CONFIG.stage_bottom(), (laid.scene_id, placed.id)


def test_a_crowded_scene_still_keeps_clear_of_the_caption():
    laid = lay(cells(list(range(16))) + [
        element(id=f"p{i}", kind="pointer", value="low, high, mid", target_id=f"c{i}")
        for i in range(0, 16, 3)
    ] + [element(id="a", kind="arrow", value="found it here", target_id="c6"),
         element(id="t", kind="text", value="Target: 23"),
         element(id="k", kind="code", value="\n".join(f"line {n}" for n in range(8)))])
    for placed in laid.elements:
        assert placed.box.bottom <= CONFIG.stage_bottom(), (placed.id, placed.box)
        assert placed.box.y >= CONFIG.stage_top(), (placed.id, placed.box)


def test_every_annotation_line_fits_inside_the_frame():
    for laid in laid_real():
        for placed in laid.elements:
            if placed.kind not in ANNOTATION_KINDS:
                continue
            for line in placed.lines:
                half = text_width(line, placed) / 2
                assert placed.box.center_x - half >= 0
                assert placed.box.center_x + half <= CONFIG.width


def test_a_pointer_at_the_end_of_a_wide_row_stays_in_frame():
    laid = lay(cells(list(range(20))) + [
        element(id="p", kind="pointer", value="high", target_id="c19")])
    pointer = laid.by_id()["p"]
    assert pointer.box.right <= CONFIG.width and pointer.box.x >= 0


# --------------------------------------------------------------------------
# 9  arrows reach their targets, and clear the words beside them
# --------------------------------------------------------------------------

def test_an_arrow_lands_on_its_target():
    laid = lay(cells([3, 7, 11]) + [
        element(id="a", kind="arrow", value="found", target_id="c1")])
    arrow = laid.by_id()["a"]
    target = arrow.target_box
    assert target.x < arrow.box.center_x < target.right
    assert arrow.box.y >= target.bottom


def test_an_arrow_beside_a_wrapped_pointer_runs_clear_of_its_words():
    """The collision found while fixing the wrap."""
    final = laid_real()[-1]
    placed = final.by_id()
    arrow, pointer = placed["note"], placed["low"]
    shaft_x = arrow.box.center_x
    assert arrow.target_box.x < shaft_x < arrow.target_box.right, "the head missed the cell"
    for line in pointer.lines:
        right_edge = pointer.box.center_x + text_width(line, pointer) / 2
        assert right_edge < shaft_x - 2, (line, right_edge, shaft_x)


def test_the_channel_is_one_rule_for_both_sides():
    shift, text_width_ = arrow_channel(88)
    assert shift + 44 <= 88 + 44  # the head stays on an 88px cell
    assert text_width_ / 2 < shift


# --------------------------------------------------------------------------
# 10, 11  nodes and stacks
# --------------------------------------------------------------------------

def test_nodes_form_one_level_row_with_pointers_centred_under_them():
    laid = lay([element(id=f"n{i}", kind="node", value=str(i)) for i in range(5)] + [
        element(id="p", kind="pointer", value="head", target_id="n0")])
    nodes = [laid.by_id()[f"n{i}"].box for i in range(5)]
    assert len({b.y for b in nodes}) == 1
    assert laid.by_id()["p"].box.center_x == nodes[0].center_x


def test_stack_items_share_a_centre_line_and_their_names_sit_level():
    laid = lay([element(id=f"s{i}", kind="stack", value=f"frame {i}") for i in range(4)] + [
        element(id="t", kind="label", value="top of the call stack", target_id="s0")])
    items = [laid.by_id()[f"s{i}"].box for i in range(4)]
    assert len({b.center_x for b in items}) == 1
    label = laid.by_id()["t"]
    assert abs(label.box.center_y - label.target_box.center_y) <= 1
    assert label.lines == ("top of the call stack",), "a beside label was cut"


# --------------------------------------------------------------------------
# 12  transitions, and content that stays put between scenes
# --------------------------------------------------------------------------

def test_the_array_does_not_move_between_scenes_of_the_real_lesson():
    """The real defect: 53 pixels higher in the last scene."""
    positions = {
        laid.by_id()["c4"].box for laid in laid_real()
    }
    assert len(positions) == 1, positions


def test_scenes_sharing_nothing_are_each_centred():
    lesson = VisualLesson(title="T", introduction="i", scenes=[
        scene(cells([1, 2, 3])),
        LessonScene(scene_id="t", purpose="step", caption="c", narration="n",
                    elements=[element(id="x", kind="text", value="Unrelated")]),
    ])
    laid = layout_lesson(lesson, CONFIG, measure_text)
    text = laid[1].by_id()["x"].box
    stage_middle = (CONFIG.stage_top() + CONFIG.stage_bottom()) // 2
    assert abs(text.center_y - stage_middle) <= 2


def test_interpolation_keeps_scale_and_lines():
    small = lay(cells(list(range(20))) + [element(id="t", kind="text", value="A b c")])
    start, end = small.by_id()["c0"], small.by_id()["c0"]
    mid = interpolate_placed(start, end, 0.5)
    assert mid.scale == start.scale < 1.0, "a shrunk cell was drawn full size mid-move"
    text = small.by_id()["t"]
    assert interpolate_placed(text, text, 0.3).lines == text.lines


def test_labels_share_a_baseline_halfway_through_a_transition():
    laid = laid_real()
    before, after = laid[1], laid[2]
    diff = diff_scenes(before, after)
    moving = [
        interpolate_placed(before.by_id()[i], after.by_id()[i], 0.5)
        for i in diff.persisting
        if before.by_id()[i].kind == "pointer"
    ]
    assert len({p.box.y for p in moving}) == 1, [p.box for p in moving]


def test_a_finished_transition_is_the_settled_frame():
    laid = laid_real()
    diff = diff_scenes(laid[2], laid[3])
    lesson = real_lesson()
    assert (
        render_transition_frame(lesson.title, laid[2], laid[3], diff, 1.0, CONFIG).tobytes()
        == render_scene_frame(lesson.title, laid[3], CONFIG).tobytes()
    )


# --------------------------------------------------------------------------
# the real Gemini lesson, captured live during this phase
# --------------------------------------------------------------------------

LIVE = Path(__file__).parent / "fixtures" / "binary_search_gemini_live.json"


def live_lesson() -> VisualLesson:
    return VisualLesson.model_validate(json.loads(LIVE.read_text(encoding="utf-8")))


def test_labels_attached_by_parent_id_sit_under_their_cells():
    """Found live: Gemini labelled cells with parent_id, not target_id.

    Laid out literally, 'Index 0' and 'Index 6' became full-width rows
    under the whole diagram, far from the cells they name.
    """
    first = layout_lesson(live_lesson(), CONFIG, measure_text)[0]
    placed = first.by_id()
    for label_id, cell_id in (("label_0", "array_0"), ("label_6", "array_6")):
        label, cell = placed[label_id], placed[cell_id]
        assert label.target_box == cell.box, label_id
        assert label.box.center_x == cell.box.center_x
        assert label.box.y == cell.box.bottom + CONFIG.attachment_gap


def test_a_group_parent_is_still_membership_not_attachment():
    laid = lay([element(id="g", kind="group", value="Range")] + cells([1, 2], parent="g") + [
        element(id="l", kind="label", value="note", parent_id="g")])
    assert laid.by_id()["l"].target_box is None


def test_a_highlighted_texts_glow_hugs_its_words():
    """Found live: the glow framed the whole 1136-pixel row."""
    from app.services.video_renderer import _text_extent

    laid = lay(cells([3, 7]) + [
        element(id="t", kind="text", value="Target: 23", state="highlighted")])
    text = laid.by_id()["t"]
    hugged = _text_extent(text, text.box)
    assert hugged.width < 260, hugged
    assert hugged.center_x == text.box.center_x


def test_every_invariant_holds_on_the_live_lesson():
    lesson = live_lesson()
    laid = layout_lesson(lesson, CONFIG, measure_text)
    for scene_layout in laid:
        annotations = [p for p in scene_layout.elements if p.kind in ANNOTATION_KINDS]
        for placed in scene_layout.elements:
            assert placed.box.y >= CONFIG.stage_top(), (scene_layout.scene_id, placed.id)
            assert placed.box.bottom <= CONFIG.stage_bottom(), (scene_layout.scene_id, placed.id)
            assert 0 <= placed.box.x and placed.box.right <= CONFIG.width
        for placed in annotations:
            if placed.target_box is not None and placed.kind == "pointer":
                assert placed.box.center_x == placed.target_box.center_x
            assert all("…" not in line for line in placed.lines), placed.lines
        for a in annotations:
            for b in annotations:
                if a.id < b.id and a.target_box == b.target_box:
                    assert a.box.bottom <= b.box.y or b.box.bottom <= a.box.y, (a.id, b.id)
    # The array holds still across every scene it appears in.
    rows = {s.by_id()["array_0"].box.y for s in laid if "array_0" in s.by_id()}
    assert len(rows) == 1, rows


def test_the_live_lesson_renders_deterministically():
    lesson = live_lesson()
    laid = layout_lesson(lesson, CONFIG, measure_text)
    once = render_scene_frame(lesson.title, laid[3], CONFIG).tobytes()
    assert once == render_scene_frame(lesson.title, laid[3], CONFIG).tobytes()


# --------------------------------------------------------------------------
# 14, 15  determinism and the white ground
# --------------------------------------------------------------------------

def test_the_real_lesson_renders_identically_every_time():
    lesson = real_lesson()
    once = [render_scene_frame(lesson.title, s, CONFIG).tobytes() for s in laid_real()]
    twice = [render_scene_frame(lesson.title, s, CONFIG).tobytes() for s in laid_real()]
    assert once == twice


def test_the_background_is_white():
    frame = render_scene_frame(real_lesson().title, laid_real()[1], CONFIG).convert("RGB")
    for point in ((2, 2), (CONFIG.width - 3, 2), (2, CONFIG.height - 3),
                  (CONFIG.width - 3, CONFIG.height - 3), (CONFIG.width // 2, 100)):
        assert frame.getpixel(point) == (255, 255, 255), point
    assert BACKGROUND == (255, 255, 255)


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
