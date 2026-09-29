"""Does the picture move while it is being explained?

The renderer used to draw each scene once and hold that frame for the
whole of its narration, so a forty-second lesson was mostly still
pictures. These tests hold the motion that replaced that to the things
that make it useful rather than decorative: new elements arrive in turn,
the element being talked about draws the eye as its scene begins and
keeps it, and none of it breaks what the rest of the pipeline relies on
— determinism, the exact landing of a transition, and a frame count the
narration track is timed against.
"""

import ast
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.models.learning import LessonElement, LessonScene, VisualLesson  # noqa: E402
from app.services import video_motion  # noqa: E402
from app.services.video_layout import (  # noqa: E402
    VideoRenderConfig,
    diff_scenes,
    layout_lesson,
    layout_scene,
)
from app.services.video_motion import (  # noqa: E402
    NO_EFFECT,
    Effect,
    ease,
    entrance,
    focused,
    hold_effects,
    hold_phase,
    newly_focused,
    ping_frames,
    pulse_frames,
    reveal_frames,
)
from app.services.video_renderer import (  # noqa: E402
    _with_motion,
    frame_count,
    iter_frames,
    measure_text,
    render_hold_frame,
    render_scene_frame,
    render_transition_frame,
)

CONFIG = VideoRenderConfig()
TINY = VideoRenderConfig(
    width=320, height=180, fps=10, min_scene_seconds=0.6,
    max_scene_seconds=1.0, fade_seconds=0.2, reveal_seconds=0.3,
    ping_seconds=0.3, pulse_seconds=0.4,
)


def element(**kwargs) -> LessonElement:
    kwargs.setdefault("state", "default")
    return LessonElement(**kwargs)


def scene(elements, scene_id="s", caption="A caption."):
    return LessonScene(scene_id=scene_id, purpose="step", elements=elements,
                       caption=caption, narration="Narration for this scene.")


def row(count=6, focus=None, state="active", muted=()):
    return [
        element(
            id=f"a{i}", kind="array", value=str(i * 3),
            state=state if i == focus else ("muted" if i in muted else "default"),
        )
        for i in range(count)
    ]


def two_scenes():
    first = scene(row(), scene_id="one")
    second = scene(
        row(focus=3)
        + [element(id="lo", kind="pointer", value="low", target_id="a1"),
           element(id="ar", kind="arrow", value="middle", target_id="a3")],
        scene_id="two",
    )
    lesson = VisualLesson(title="Motion", introduction="i", scenes=[first, second])
    return lesson, layout_lesson(lesson, CONFIG, measure_text)


# --------------------------------------------------------------------------
# easing
# --------------------------------------------------------------------------

def test_easing_is_exact_at_both_ends():
    """The last frame of a transition must equal the next settled frame."""
    assert ease(0.0) == 0.0
    assert ease(1.0) == 1.0
    assert ease(-3.0) == 0.0
    assert ease(7.0) == 1.0


def test_easing_starts_and_ends_slowly_and_never_goes_backwards():
    samples = [ease(i / 100) for i in range(101)]
    assert samples == sorted(samples), "an eased move went backwards"
    assert ease(0.1) < 0.1 and ease(0.9) > 0.9, "not eased at the ends"
    assert abs(ease(0.5) - 0.5) < 1e-9


# --------------------------------------------------------------------------
# arriving
# --------------------------------------------------------------------------

def test_new_elements_arrive_in_turn_not_all_at_once():
    lesson, laid = two_scenes()
    ids = [e.id for e in laid[0].elements]
    effects = entrance(laid[0], ids, 0.35)

    alphas = [effects[i].alpha for i in ids]
    assert alphas[0] > alphas[-1], "the row did not cascade"
    assert alphas == sorted(alphas, reverse=True), "the cascade is out of order"


def test_everything_has_fully_arrived_by_the_end():
    lesson, laid = two_scenes()
    ids = [e.id for e in laid[1].elements]
    for effect in entrance(laid[1], ids, 1.0).values():
        assert effect.alpha == 1.0
        assert effect.offset_y == 0
        assert effect.draw == 1.0


def test_a_long_row_still_finishes_on_time():
    laid = layout_scene(scene(row(count=30)), CONFIG, measure_text)
    ids = [e.id for e in laid.elements]
    assert all(e.alpha == 1.0 for e in entrance(laid, ids, 1.0).values())
    # And the last cell is not left invisible for most of the entrance.
    assert entrance(laid, ids, 0.8)[ids[-1]].alpha > 0.2


def test_annotations_wait_for_what_they_point_at():
    lesson, laid = two_scenes()
    effects = entrance(laid[1], ["a3", "lo", "ar"], 0.2)
    assert effects["a3"].alpha > 0
    assert effects["lo"].alpha == 0.0, "a pointer arrived before its target"
    assert effects["ar"].alpha == 0.0


def test_a_pointer_rises_into_place_and_an_arrow_draws_itself():
    lesson, laid = two_scenes()
    effects = entrance(laid[1], ["lo", "ar"], 0.6)

    assert effects["lo"].offset_y > 0, "the pointer did not rise from below"
    assert 0.0 < effects["ar"].draw < 1.0, "the arrow did not draw itself in"
    assert effects["lo"].draw == 1.0 and effects["ar"].offset_y == 0


def test_a_part_drawn_arrow_reaches_only_part_way_to_its_target():
    lesson, laid = two_scenes()
    arrow = laid[1].by_id()["ar"]

    half = _with_motion(arrow, Effect(draw=0.5)).target_box
    full = _with_motion(arrow, Effect(draw=1.0)).target_box

    assert full == arrow.target_box
    assert arrow.target_box.bottom < half.bottom < arrow.box.y, (
        "a half-drawn arrow's tip is not between its label and its target")


def test_no_effect_changes_nothing():
    lesson, laid = two_scenes()
    for placed in laid[1].elements:
        assert _with_motion(placed, NO_EFFECT) is placed


# --------------------------------------------------------------------------
# holding: what is being explained draws the eye
# --------------------------------------------------------------------------

def test_the_focus_is_the_highlighted_or_active_content():
    lesson, laid = two_scenes()
    assert focused(laid[0]) == []
    assert focused(laid[1]) == ["a3"]


def test_a_newly_focused_element_rings_as_its_scene_begins():
    lesson, laid = two_scenes()
    assert newly_focused(laid[1], laid[0]) == ["a3"]

    start = hold_effects(laid[1], laid[0], 3, False, CONFIG)
    assert start["a3"].ping is not None and 0 < start["a3"].ping < 1

    later = hold_effects(laid[1], laid[0], ping_frames(CONFIG) + 5, False, CONFIG)
    assert later["a3"].ping is None, "the ring never stopped"


def test_an_element_that_stays_focused_rings_only_once():
    """A ring on every scene would stop meaning anything."""
    lesson, laid = two_scenes()
    assert newly_focused(laid[1], laid[1]) == []
    effects = hold_effects(laid[1], laid[1], 2, False, CONFIG)
    assert effects["a3"].ping is None


def test_the_focus_glows_throughout_the_hold():
    lesson, laid = two_scenes()
    period = pulse_frames(CONFIG)
    base = ping_frames(CONFIG) + period
    strengths = [
        hold_effects(laid[1], laid[0], base + f, False, CONFIG)["a3"].halo
        for f in range(period)
    ]
    assert max(strengths) > 0.8, "the glow never became noticeable"
    assert min(strengths) < 0.05, "the glow does not breathe"


def test_pointers_aimed_at_the_focus_lean_toward_it():
    lesson, laid = two_scenes()
    period = pulse_frames(CONFIG)
    # Past the ring, at the top of the glow's swell.
    peak = period * (1 + ping_frames(CONFIG) // period) + period // 2
    effects = hold_effects(laid[1], laid[0], peak, False, CONFIG)

    assert effects["ar"].offset_y < 0, "the arrow at the focus did not lean in"
    # The pointer aimed at an unfocused cell stays where it is.
    assert effects.get("lo", NO_EFFECT).offset_y == 0


def test_the_first_scene_builds_itself_on_screen():
    lesson, laid = two_scenes()
    opening = hold_effects(laid[0], None, 0, True, CONFIG)
    assert all(e.alpha == 0.0 for e in opening.values()), "frame one was not empty"

    built = hold_effects(laid[0], None, reveal_frames(CONFIG), True, CONFIG)
    assert all(e.alpha == 1.0 for e in built.values()) or not built


def test_a_scene_with_nothing_to_point_at_holds_still():
    """Motion is for explaining. A scene with no focus does not wobble."""
    lesson, laid = two_scenes()
    for frame in (0, 10, 100):
        assert hold_phase(laid[0], laid[1], frame, False, CONFIG) == ("static",)
    assert (
        render_hold_frame("T", laid[0], laid[1], 40, False, CONFIG).tobytes()
        == render_scene_frame("T", laid[0], CONFIG).tobytes()
    )


def test_a_hold_begins_exactly_where_its_transition_ended():
    """No jump between the last transition frame and the first hold frame.

    The glow starts at zero, and an element that was already the focus
    sends no ring, so frame zero of the hold is the settled frame.
    """
    lesson, laid = two_scenes()
    assert (
        render_hold_frame("T", laid[1], laid[1], 0, False, CONFIG).tobytes()
        == render_scene_frame("T", laid[1], CONFIG).tobytes()
    )


# --------------------------------------------------------------------------
# what the pipeline relies on
# --------------------------------------------------------------------------

def test_a_finished_transition_still_lands_on_the_settled_frame():
    lesson, laid = two_scenes()
    diff = diff_scenes(laid[0], laid[1])
    assert (
        render_transition_frame("T", laid[0], laid[1], diff, 1.0, CONFIG).tobytes()
        == render_scene_frame("T", laid[1], CONFIG).tobytes()
    )


def test_frames_with_the_same_phase_are_the_same_picture():
    lesson, laid = two_scenes()
    period = pulse_frames(CONFIG)
    frame = ping_frames(CONFIG) + 7
    assert hold_phase(laid[1], laid[0], frame, False, CONFIG) == hold_phase(
        laid[1], laid[0], frame + period, False, CONFIG)
    assert (
        render_hold_frame("T", laid[1], laid[0], frame, False, CONFIG).tobytes()
        == render_hold_frame("T", laid[1], laid[0], frame + period, False, CONFIG).tobytes()
    )


def test_the_repeating_glow_is_drawn_once_and_reused():
    """What keeps an animated hold as cheap as the still it replaced."""
    focus_scene = scene(row(focus=2), scene_id="f")
    lesson = VisualLesson(title="T", introduction="i",
                          scenes=[focus_scene, scene(row(), scene_id="g")])
    config = VideoRenderConfig(
        width=320, height=180, fps=10, min_scene_seconds=3.0,
        max_scene_seconds=3.0, fade_seconds=0.2, reveal_seconds=0.3,
        ping_seconds=0.3, pulse_seconds=0.4,
    )
    frames = list(iter_frames(lesson, config))
    distinct = {id(frame) for frame in frames}
    assert len(distinct) < len(frames) // 2, (
        f"{len(distinct)} distinct images for {len(frames)} frames")


def test_the_frame_count_is_unchanged_by_motion():
    """The narration track is timed against this number."""
    lesson, _ = two_scenes()
    assert frame_count(lesson, TINY) == sum(1 for _ in iter_frames(lesson, TINY))


def test_the_animation_is_deterministic():
    lesson, _ = two_scenes()
    first = [frame.tobytes() for frame in iter_frames(lesson, TINY)]
    second = [frame.tobytes() for frame in iter_frames(lesson, TINY)]
    assert first == second


def test_every_frame_is_the_right_size():
    lesson, _ = two_scenes()
    for frame in iter_frames(lesson, TINY):
        assert frame.size == (TINY.width, TINY.height)


def test_motion_is_arithmetic_with_no_font_engine_or_encoder():
    tree = ast.parse(Path(video_motion.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
    assert imported == {"dataclasses", "math", "app.services.video_layout"}, imported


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
