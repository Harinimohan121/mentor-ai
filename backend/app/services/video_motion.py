"""How things move: the timing half of animation.

The renderer used to animate only between scenes. A scene was drawn
once and that single frame was held for as long as its narration took —
five, eight, ten seconds of a picture that did not change while a voice
explained it. The only movement in a forty-second lesson was a
half-second fade every so often, which is why it read as a slideshow.

This module decides what moves, and when, so the picture follows the
explanation:

  entering elements cascade in, one after another, rather than all
  appearing at once; a pointer rises into place and an arrow draws
  itself toward what it points at

  an element that has just become the focus — highlighted or active —
  sends out a ring the moment its scene begins, which is the moment the
  narration starts talking about it

  while the scene holds, the focused element glows gently and every
  pointer or arrow aimed at it nudges toward it, so the eye is kept on
  the thing being explained

  movement between scenes eases in and out instead of travelling at
  constant speed, which is what makes motion look intentional

Everything here is a pure function of the scene and a frame number. No
clock, no randomness, no state between calls: the same lesson animates
identically every time, which is what the rest of the pipeline relies on.

Pillow is deliberately absent. Like video_layout, this is arithmetic —
the renderer turns its answers into pixels.
"""

from dataclasses import dataclass
from math import cos, pi

from app.services.video_layout import SceneLayout, VideoRenderConfig

# Kinds that can be the focus of a scene: the things a learner is asked
# to look at. Pointers, labels and arrows are how attention is directed,
# so they respond to focus rather than receiving it; a group is a frame
# around other things.
FOCUSABLE = frozenset({"array", "node", "stack", "code", "text"})
FOCUS_STATES = frozenset({"highlighted", "active"})
ANNOTATIONS = frozenset({"pointer", "label", "arrow"})


def ease(t: float) -> float:
    """Smoothstep: slow out, quick through the middle, slow in.

    Exact at both ends rather than approximately so, because the last
    frame of a transition has to be byte-identical to the first frame of
    the scene it lands on — the same care lerp takes.
    """
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    return t * t * (3.0 - 2.0 * t)


def ease_out(t: float) -> float:
    """Fast then slow — how a ring spreads."""
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    return 1.0 - (1.0 - t) ** 3


@dataclass(frozen=True)
class Effect:
    """What one element looks like at one instant, beyond where it is.

    All defaults are "no effect", so an element with a default Effect is
    drawn exactly as the settled frame draws it.
    """

    alpha: float = 1.0          # multiplies the element's opacity
    offset_y: int = 0           # pixels; a pointer rising in or nudging
    draw: float = 1.0           # 0..1 of an arrow's shaft drawn so far
    halo: float = 0.0           # 0..1 strength of the focus glow
    ping: float | None = None   # 0..1 progress of the focus ring, or none


NO_EFFECT = Effect()


# --------------------------------------------------------------------------
# entering
# --------------------------------------------------------------------------

def entrance(layout: SceneLayout, ids: list[str], progress: float) -> dict[str, Effect]:
    """How far along its own entrance each entering element is.

    Content cascades: the first cell of an array lands a little before
    the second, and so on down the list, so a row of values reads as a
    row being laid out rather than a block switching on. The whole spread
    is capped so a twenty-cell row still finishes on time.

    Annotations wait until the content is mostly there — a pointer at a
    cell that has not appeared yet points at nothing — then a pointer
    rises into place and an arrow draws itself toward its target.

    Every element reaches exactly 1.0 at progress 1.0, which is what
    lets a finished transition match the settled frame.
    """
    by_id = layout.by_id()
    content = [i for i in ids if i in by_id and by_id[i].kind not in ANNOTATIONS]
    annotations = [i for i in ids if i in by_id and by_id[i].kind in ANNOTATIONS]

    effects: dict[str, Effect] = {}

    spread = min(0.5, 0.05 * max(0, len(content) - 1))
    for index, identity in enumerate(content):
        delay = spread * index / (len(content) - 1) if len(content) > 1 else 0.0
        local = ease(_window(progress, delay, 1.0 - spread))
        effects[identity] = Effect(alpha=local)

    for identity in annotations:
        local = ease(_window(progress, 0.35, 0.65))
        kind = by_id[identity].kind
        effects[identity] = Effect(
            alpha=local,
            offset_y=round((1.0 - local) * 16) if kind == "pointer" else 0,
            draw=local if kind == "arrow" else 1.0,
        )

    return effects


def _window(progress: float, start: float, length: float) -> float:
    """Progress through a sub-interval [start, start + length], clamped."""
    if length <= 0:
        return 1.0 if progress >= start else 0.0
    return max(0.0, min(1.0, (progress - start) / length))


# --------------------------------------------------------------------------
# holding
# --------------------------------------------------------------------------

def focused(layout: SceneLayout) -> list[str]:
    """The elements this scene is about: highlighted or active content."""
    return [
        element.id for element in layout.elements
        if element.kind in FOCUSABLE and element.state in FOCUS_STATES
    ]


def newly_focused(layout: SceneLayout, previous: SceneLayout | None) -> list[str]:
    """Focused here and not focused, or not present, in the scene before.

    Only these send out a ring. An element that stays highlighted across
    three scenes glows throughout but rings once, when it first became
    the focus — a ring on every scene would stop meaning anything.
    """
    before = previous.by_id() if previous is not None else {}
    fresh = []
    for identity in focused(layout):
        earlier = before.get(identity)
        if earlier is None or earlier.state != layout.by_id()[identity].state:
            fresh.append(identity)
    return fresh


def _frames(seconds: float, config: VideoRenderConfig) -> int:
    return max(1, round(seconds * config.fps))


def reveal_frames(config: VideoRenderConfig) -> int:
    return _frames(config.reveal_seconds, config)


def ping_frames(config: VideoRenderConfig) -> int:
    return _frames(config.ping_seconds, config)


def pulse_frames(config: VideoRenderConfig) -> int:
    return _frames(config.pulse_seconds, config)


def hold_phase(
    layout: SceneLayout,
    previous: SceneLayout | None,
    frame: int,
    first: bool,
    config: VideoRenderConfig,
) -> tuple:
    """Which frames of a hold are the same picture.

    The encoder needs a frame for every thirtieth of a second, but most
    of a long hold is a repeating glow. Returning the same key for
    frames that look the same lets the renderer draw one cycle and reuse
    it, which keeps an animated hold about as cheap to render as the
    static one it replaced.

      ("static",)        identical to the settled frame
      ("unique", frame)  its own picture: the reveal or the ring
      ("cycle", step)    one step of the repeating glow
    """
    start = reveal_frames(config) if first else 0
    if frame < start:
        return ("unique", frame)

    local = frame - start
    if newly_focused(layout, previous) and local < ping_frames(config):
        return ("unique", frame)

    if not focused(layout):
        return ("static",)

    step = (local % pulse_frames(config)) // config.pulse_step_frames
    return ("cycle", step)


def hold_effects(
    layout: SceneLayout,
    previous: SceneLayout | None,
    frame: int,
    first: bool,
    config: VideoRenderConfig,
) -> dict[str, Effect]:
    """Every element's effect at `frame` frames into its scene's hold."""
    by_id = layout.by_id()
    effects: dict[str, Effect] = {}

    # The first scene has no transition to arrive through, so it builds
    # itself on screen instead of simply being there on frame one.
    start = reveal_frames(config) if first else 0
    if frame < start:
        return entrance(layout, [e.id for e in layout.elements], frame / start)

    local = frame - start
    focus = set(focused(layout))
    fresh = set(newly_focused(layout, previous))

    # The glow is quantised to the same steps hold_phase keys on, so two
    # frames given one key really are one picture.
    period = pulse_frames(config)
    step = (local % period) // config.pulse_step_frames
    phase = (step * config.pulse_step_frames) / period
    swell = 0.5 - 0.5 * cos(2 * pi * phase)

    ring_frames = ping_frames(config)
    for identity in focus:
        strength = 1.0 if by_id[identity].state == "active" else 0.7
        ping = local / ring_frames if identity in fresh and local < ring_frames else None
        effects[identity] = Effect(halo=swell * strength, ping=ping)

    # Pointers and arrows aimed at the focus lean toward it in time with
    # the glow. Upward, because they hang beneath what they point at.
    for element in layout.elements:
        if element.kind not in ("pointer", "arrow") or element.target_box is None:
            continue
        # Only annotations hanging beneath their target lean up into it;
        # one set beside a stack item has nothing above it to lean at.
        if element.box.y < element.target_box.bottom:
            continue
        target = next(
            (by_id[i] for i in focus if by_id[i].box == element.target_box), None
        )
        if target is not None:
            effects[element.id] = Effect(
                offset_y=-round(config.nudge_pixels * swell)
            )

    return effects
