"""The renderer audited against a lesson built to break it.

`fixtures/renderer_audit.json` is deliberately adversarial: a fourteen-
value row with seven pointer names, several on one cell, a long label
and an arrow sharing a target; a linked list with a five-digit node; a
call stack with a frame too long for the default width and names beside
its frames; a listing longer than the panel; groups around part of a
row, around nodes, and around nothing; and a scene with every band at
once. Rendering it and looking at the frames found defects the other
suites did not:

  every band reserved the scene's deepest annotation stack, so a crowded
  scene shrank to fit empty space and still ran past the caption rule
  a group's padding ran its outline through the cell next to it
  an empty group was drawn over the groups and names above it
  '99999' was cut to '999…' in a fixed-size node, and a long stack frame
  was cut by a fixed width
  an arrow sharing a node with 'current' ran its shaft through the word
  an active stack frame rose into the frame above it
  names beside a stack floated 150 pixels from their frame, and a
  pointer there was drawn as an upward tick aimed at nothing

Each is asserted here, generically — nothing below knows what lesson it
is looking at beyond the ids it checks.
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.models.learning import VisualLesson  # noqa: E402
from app.services.video_layout import VideoRenderConfig, layout_lesson  # noqa: E402
from app.services.video_renderer import (  # noqa: E402
    BACKGROUND,
    STATE_STYLES,
    _lift,
    measure_text,
    render_scene_frame,
)

CONFIG = VideoRenderConfig()
FIXTURE = Path(__file__).parent / "fixtures" / "renderer_audit.json"
ANNOTATIONS = ("pointer", "label", "arrow")


def lesson() -> VisualLesson:
    return VisualLesson.model_validate(json.loads(FIXTURE.read_text(encoding="utf-8")))


def laid():
    return layout_lesson(lesson(), CONFIG, measure_text)


def scene(scene_id):
    return next(s for s in laid() if s.scene_id == scene_id)


def overlaps(a, b):
    return not (a.right <= b.x or b.right <= a.x or a.bottom <= b.y or b.bottom <= a.y)


def annotation_size(placed):
    return max(10, round(CONFIG.attached_size * placed.scale))


# --------------------------------------------------------------------------
# nothing outside the stage, nothing cut, nothing on top of anything
# --------------------------------------------------------------------------

def test_every_element_stays_inside_the_stage():
    for s in laid():
        for p in s.elements:
            assert p.box.x >= 0 and p.box.right <= CONFIG.width, (s.scene_id, p.id, p.box)
            assert p.box.y >= CONFIG.stage_top(), (s.scene_id, p.id, p.box)
            assert p.box.bottom <= CONFIG.stage_bottom(), (s.scene_id, p.id, p.box)


def test_a_full_scene_keeps_clear_space_at_the_stage_edges():
    for s in laid():
        top = min(p.box.y for p in s.elements)
        bottom = max(p.box.bottom for p in s.elements)
        assert top >= CONFIG.stage_top() + CONFIG.stage_padding, (s.scene_id, top)
        assert bottom <= CONFIG.stage_bottom() - CONFIG.stage_padding + 1, (s.scene_id, bottom)


def test_no_name_is_cut_or_wider_than_its_box():
    for s in laid():
        for p in s.elements:
            if p.kind not in ANNOTATIONS:
                continue
            for line in p.lines:
                assert "…" not in line, (s.scene_id, p.id, line)
                assert measure_text(line, annotation_size(p)) <= p.box.width + 1, (p.id, line)


def test_no_annotation_sits_on_anything_but_its_own_group():
    for s in laid():
        for a in s.elements:
            if a.kind not in ANNOTATIONS:
                continue
            for o in s.elements:
                if o is a or o.kind == "group":
                    continue
                assert not overlaps(a.box, o.box), (s.scene_id, a.id, o.id)


# --------------------------------------------------------------------------
# space is reserved where it is used
# --------------------------------------------------------------------------

def test_a_band_without_annotations_reserves_no_space_under_it():
    s = scene("everything_at_once").by_id()
    stack_bottom = max(s[i].box.bottom for i in ("k0", "k1"))
    gap = s["c0"].box.y - stack_bottom
    # One band gap (scaled), not a three-line annotation depth.
    assert gap <= CONFIG.band_gap + 2, gap


def test_the_crowded_scene_is_not_shrunk_to_fit_space_it_never_uses():
    s = scene("everything_at_once").by_id()
    assert s["a3"].scale >= 0.55, s["a3"].scale


# --------------------------------------------------------------------------
# groups
# --------------------------------------------------------------------------

def test_a_group_around_part_of_a_row_stops_short_of_the_next_cell():
    for scene_id, group_id, outsiders in (
        ("dense_array", "window", ("a0", "a6")),
        ("groups_and_small", "pair", ("b2",)),
    ):
        s = scene(scene_id).by_id()
        for outsider in outsiders:
            assert not overlaps(s[group_id].box, s[outsider].box), (scene_id, outsider)


def test_a_group_still_frames_its_members():
    s = scene("dense_array").by_id()
    group = s["window"].box
    for member in ("a1", "a2", "a3", "a4", "a5"):
        box = s[member].box
        assert group.x <= box.x and box.right <= group.right
        assert group.y <= box.y and box.bottom <= group.bottom


def test_an_empty_group_has_a_place_of_its_own():
    s = scene("groups_and_small")
    empty = s.by_id()["empty"].box
    for p in s.elements:
        if p.id != "empty":
            assert not overlaps(empty, p.box), p.id


# --------------------------------------------------------------------------
# nodes and stacks hold their values
# --------------------------------------------------------------------------

def test_a_node_is_wide_enough_for_its_value():
    s = scene("linked_nodes").by_id()
    node = s["n4"]
    size = max(11, round(CONFIG.node_size * node.scale))
    assert measure_text("99999", size) <= node.box.width - 10


def test_a_long_stack_frame_is_shown_whole():
    s = scene("call_stack").by_id()
    frame = s["s1"]
    size = max(10, round(CONFIG.stack_size * frame.scale))
    assert measure_text(frame.value, size) <= frame.box.width - 12


def test_an_emphasised_stack_frame_never_rises_into_the_one_above():
    s = scene("call_stack").by_id()
    frame = s["s3"]
    lift = _lift(frame, STATE_STYLES["active"], CONFIG)
    above = s["s4"]
    assert frame.box.y + lift >= above.box.bottom, (frame.box, lift, above.box)


def test_names_beside_a_stack_sit_next_to_their_frame():
    s = scene("call_stack").by_id()
    for name in ("top", "base", "here"):
        p = s[name]
        assert p.box.x - p.target_box.right == CONFIG.attachment_gap, (name, p.box)
        assert abs(p.box.center_y - p.target_box.center_y) <= 1
        words = measure_text(p.value, annotation_size(p))
        assert p.box.width <= words + 40, (name, p.box.width, words)


def test_a_pointer_beside_a_stack_points_at_its_frame():
    """Pixels: the mark is drawn in the gap right next to the frame."""
    s = scene("call_stack")
    frame = render_scene_frame(lesson().title, s, CONFIG).convert("RGB")
    p = s.by_id()["here"]
    gap_x = p.target_box.right + 6
    column = [frame.getpixel((gap_x, y)) for y in range(p.box.y, p.box.bottom)]
    assert any(px != BACKGROUND for px in column), "nothing points at the frame"


# --------------------------------------------------------------------------
# arrows
# --------------------------------------------------------------------------

def test_an_arrow_beside_a_long_word_runs_clear_of_it():
    s = scene("linked_nodes").by_id()
    arrow, word = s["ins"], s["cur"]
    head_x = arrow.anchor_x if arrow.anchor_x is not None else arrow.box.center_x
    start = (arrow.box.center_x, arrow.box.y)
    end = (head_x, arrow.target_box.bottom + 4)
    half = measure_text(word.lines[0], annotation_size(word)) / 2
    text_left, text_right = word.box.center_x - half, word.box.center_x + half
    text_top, text_bottom = word.box.y + 8, word.box.bottom
    for step in range(41):
        t = step / 40
        x = start[0] + (end[0] - start[0]) * t
        y = start[1] + (end[1] - start[1]) * t
        if text_top <= y <= text_bottom:
            assert not (text_left - 2 <= x <= text_right + 2), (x, y)
    assert arrow.target_box.x < head_x < arrow.target_box.right, "the head missed"


def test_every_arrow_head_lands_on_its_target():
    for s in laid():
        for p in s.elements:
            if p.kind == "arrow" and p.target_box is not None:
                x = p.anchor_x if p.anchor_x is not None else p.box.center_x
                assert p.target_box.x < x < p.target_box.right, (s.scene_id, p.id)


# --------------------------------------------------------------------------
# the same rules over every fixture, including two real Gemini lessons
# --------------------------------------------------------------------------

def test_every_fixture_meets_the_generic_rules():
    for path in sorted(FIXTURE.parent.glob("*.json")):
        data = VisualLesson.model_validate(json.loads(path.read_text(encoding="utf-8")))
        for s in layout_lesson(data, CONFIG, measure_text):
            for p in s.elements:
                where = (path.name, s.scene_id, p.id)
                assert p.box.x >= 0 and p.box.right <= CONFIG.width, where
                assert CONFIG.stage_top() <= p.box.y, where
                assert p.box.bottom <= CONFIG.stage_bottom(), where
                if p.kind in ANNOTATIONS:
                    assert all("…" not in line for line in p.lines), (where, p.lines)
                    if p.kind == "pointer" and p.target_box is not None                             and p.box.x < p.target_box.right and p.box.right > p.target_box.x:
                        assert p.box.center_x == p.target_box.center_x, where
                    for o in s.elements:
                        if o is not p and o.kind != "group":
                            assert not overlaps(p.box, o.box), (where, o.id)


# --------------------------------------------------------------------------
# determinism and the ground
# --------------------------------------------------------------------------

def test_the_audit_lesson_renders_identically_twice():
    title = lesson().title
    first = [render_scene_frame(title, s, CONFIG).tobytes() for s in laid()]
    second = [render_scene_frame(title, s, CONFIG).tobytes() for s in laid()]
    assert first == second


def test_the_ground_is_still_white():
    frame = render_scene_frame(lesson().title, laid()[0], CONFIG).convert("RGB")
    assert frame.getpixel((3, 3)) == (255, 255, 255)
    assert frame.getpixel((CONFIG.width - 3, CONFIG.height - 3)) == (255, 255, 255)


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
