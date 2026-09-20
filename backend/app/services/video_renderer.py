"""Turns a VisualLesson into an MP4, deterministically and offline.

The other half of rendering: this module draws pixels and encodes them.
Where things go and how long they stay is video_layout's job, which is
why almost nothing here computes a coordinate.

Two rules define this service:

  It never calls Gemini. The lesson arrives already written; rendering it
  is arithmetic and drawing, and a model has no part in it. There is no
  import of app.services.gemini anywhere in this file, and a test
  enforces that.

  It is deterministic. No randomness, no clock, no uuid, no iteration
  over an unordered set. The same lesson renders to the same frames every
  time, so a change in the output means a change in the lesson or in this
  code, never in the weather.

Encoding goes through imageio-ffmpeg, which ships its own ffmpeg binary,
so nothing here depends on ffmpeg being installed on the machine.
"""

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw, ImageFont

from app.models.learning import VisualLesson, validate_visual_lesson
from app.services.video_layout import (
    Box,
    DRAW_ORDER,
    PlacedElement,
    SceneDiff,
    SceneLayout,
    UnsupportedElementKind,
    VideoRenderConfig,
    build_timeline,
    code_lines,
    diff_scenes,
    interpolate_placed,
    layout_lesson,
    lerp,
)

__all__ = [
    "RenderError",
    "UnsupportedElementKind",
    "VideoRenderConfig",
    "default_output_path",
    "render_visual_lesson",
]


class RenderError(RuntimeError):
    """Rendering could not be completed."""


# --------------------------------------------------------------------------
# palette and type
# --------------------------------------------------------------------------

# The frontend's dark tokens, so a rendered video and the interactive
# view look like the same product. Hard-coded on purpose: a lesson cannot
# choose a colour, and there is no field through which it could try.
BACKGROUND = (10, 12, 15)
SURFACE = (23, 27, 33)
BORDER = (48, 56, 68)
TEXT = (231, 234, 238)
TEXT_MUTED = (148, 158, 171)
TEXT_FAINT = (104, 114, 127)
ACCENT = (109, 124, 247)
ACCENT_SOFT = (28, 33, 64)
ACCENT_BRIGHT = (130, 144, 255)
OK = (70, 181, 135)
OK_SOFT = (16, 42, 34)


@dataclass(frozen=True)
class StateStyle:
    """How one VisualState looks. Renderer-owned, never lesson-owned."""

    fill: tuple[int, int, int]
    border: tuple[int, int, int]
    text: tuple[int, int, int]
    border_width: int
    opacity: float
    lift: int  # pixels raised, so emphasis reads without relying on colour


# The four states of the Phase 1 vocabulary. Deliberately concept-free:
# these say how strongly to draw something, not what it means, because
# what it means belongs to the caption and the narration.
STATE_STYLES: dict[str, StateStyle] = {
    "default": StateStyle(SURFACE, BORDER, TEXT_MUTED, 1, 1.0, 0),
    "highlighted": StateStyle(ACCENT_SOFT, ACCENT, TEXT, 2, 1.0, -6),
    "active": StateStyle(OK_SOFT, OK, TEXT, 3, 1.0, -10),
    "muted": StateStyle(BACKGROUND, BORDER, TEXT_FAINT, 1, 0.42, 0),
}

# Tried in order; the bundled Pillow font is the guaranteed fallback so
# rendering never depends on what the machine happens to have installed.
FONT_CANDIDATES = ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf")

# Code wants a monospace face, because alignment is most of what makes a
# listing readable. Same fallback chain, ending at Pillow's bundled font
# — which is proportional, so code still renders, just less tidily.
MONO_CANDIDATES = ("consola.ttf", "cour.ttf", "DejaVuSansMono.ttf",
                   "LiberationMono-Regular.ttf")

_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def _resolve_font(
    candidates: tuple[str, ...], size: int, key: str
) -> ImageFont.FreeTypeFont:
    """Resolve a face once and reuse it.

    Deterministic on any given machine. Across machines the face may
    differ if one has Segoe UI and another does not, which changes
    glyph widths and therefore where text wraps — the layout, timing and
    frame count are unaffected.
    """
    cached = _font_cache.get((key, size))
    if cached is not None:
        return cached

    for name in candidates:
        try:
            font = ImageFont.truetype(name, size)
            break
        except OSError:
            continue
    else:
        font = ImageFont.load_default(size=size)

    _font_cache[(key, size)] = font
    return font


def _font(size: int) -> ImageFont.FreeTypeFont:
    return _resolve_font(FONT_CANDIDATES, size, "sans")


def _mono_font(size: int) -> ImageFont.FreeTypeFont:
    return _resolve_font(MONO_CANDIDATES, size, "mono")


# --------------------------------------------------------------------------
# text helpers
# --------------------------------------------------------------------------

def wrap_text(
    text: str, font: ImageFont.FreeTypeFont, max_width: int
) -> list[str]:
    """Greedy word wrap. Deterministic for a given font and width.

    A single word longer than the line is left to overflow rather than
    being broken mid-word: hyphenating 'quicksort' would read worse than
    a slightly wide line, and a caption is short enough that it is rare.
    """
    words = text.split()
    if not words:
        return []

    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if font.getlength(candidate) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def _fit_single_line(
    text: str, font: ImageFont.FreeTypeFont, max_width: int
) -> str:
    """Truncate with an ellipsis so a long value cannot escape its box."""
    if font.getlength(text) <= max_width:
        return text
    ellipsis = "…"
    trimmed = text
    while trimmed and font.getlength(trimmed + ellipsis) > max_width:
        trimmed = trimmed[:-1]
    return trimmed + ellipsis


def _draw_centred(
    draw: ImageDraw.ImageDraw,
    box: Box,
    text: str,
    font: ImageFont.FreeTypeFont,
    colour: tuple[int, int, int, int],
) -> None:
    draw.text(
        (box.center_x, box.center_y), text, font=font, fill=colour, anchor="mm"
    )


def _rgba(colour: tuple[int, int, int], opacity: float) -> tuple[int, int, int, int]:
    return (*colour, max(0, min(255, round(255 * opacity))))


def _lerp_colour(
    start: tuple[int, int, int], end: tuple[int, int, int], progress: float
) -> tuple[int, int, int]:
    """Straight-line blend per channel, rounded to whole values."""
    return tuple(  # type: ignore[return-value]
        round(lerp(a, b, progress)) for a, b in zip(start, end)
    )


def interpolate_style(
    start: StateStyle, end: StateStyle, progress: float
) -> StateStyle:
    """A visual treatment part way between two states.

    What makes 'default -> highlighted' read as a change rather than a
    jump: the fill, border and text colours slide, the element rises, and
    a muted element fades out of the way over the same moment. Border
    width is rounded because a stroke cannot be 1.4 pixels wide.
    """
    progress = max(0.0, min(1.0, progress))
    return StateStyle(
        fill=_lerp_colour(start.fill, end.fill, progress),
        border=_lerp_colour(start.border, end.border, progress),
        text=_lerp_colour(start.text, end.text, progress),
        border_width=round(lerp(start.border_width, end.border_width, progress)),
        opacity=lerp(start.opacity, end.opacity, progress),
        lift=round(lerp(start.lift, end.lift, progress)),
    )


# --------------------------------------------------------------------------
# drawing one element
#
# One function per kind, all with the same signature, all reached through
# the DRAWERS registry below. Adding a primitive means writing one of
# these and naming it there; nothing in the rendering loop changes.
# --------------------------------------------------------------------------

def _draw_array(draw, element, config, style, alpha, box):
    draw.rounded_rectangle(
        [box.x, box.y, box.right, box.bottom],
        radius=8,
        fill=_rgba(style.fill, alpha),
        outline=_rgba(style.border, alpha),
        width=style.border_width,
    )
    font = _font(config.cell_size)
    _draw_centred(
        draw, box, _fit_single_line(element.value, font, box.width - 12),
        font, _rgba(style.text, alpha),
    )


def _draw_text(draw, element, config, style, alpha, box):
    font = _font(config.text_size)
    lines = wrap_text(element.value, font, box.width)
    line_height = config.text_size + 8
    start_y = box.center_y - (len(lines) - 1) * line_height // 2
    for index, line in enumerate(lines):
        draw.text(
            (config.width // 2, start_y + index * line_height),
            line, font=font, fill=_rgba(style.text, alpha), anchor="mm",
        )


def _draw_label(draw, element, config, style, alpha, box):
    font = _font(config.attached_size)
    _draw_centred(
        draw, box, _fit_single_line(element.value, font, box.width),
        font, _rgba(style.border, alpha),
    )
    if element.target_box is not None:
        # A short tick joining the label to what it names, so the
        # association survives a crowded row.
        draw.line(
            [
                (box.center_x, box.y - config.attachment_gap + 4),
                (box.center_x, box.y - 2),
            ],
            fill=_rgba(style.border, alpha), width=2,
        )


def _draw_pointer(draw, element, config, style, alpha, box):
    colour = _rgba(style.border, alpha)
    tip_y = box.y - config.attachment_gap + 2
    half = 9
    # A triangle aimed up at the target, then the pointer's own text
    # beneath it.
    draw.polygon(
        [
            (box.center_x, tip_y),
            (box.center_x - half, tip_y + half + 2),
            (box.center_x + half, tip_y + half + 2),
        ],
        fill=colour,
    )
    font = _font(config.attached_size)
    draw.text(
        (box.center_x, box.bottom - 6),
        _fit_single_line(element.value, font, box.width + 24),
        font=font, fill=colour, anchor="ms",
    )


def _draw_arrow(draw, element, config, style, alpha, box):
    """A shaft running up to the edge of the target, with a head on it."""
    colour = _rgba(style.border, alpha)

    if element.target_box is not None:
        head_y = element.target_box.bottom + 5
        draw.line(
            [(box.center_x, box.y), (box.center_x, head_y + 8)],
            fill=colour, width=2,
        )
        half = 7
        draw.polygon(
            [
                (box.center_x, head_y),
                (box.center_x - half, head_y + half + 2),
                (box.center_x + half, head_y + half + 2),
            ],
            fill=colour,
        )

    font = _font(config.attached_size)
    draw.text(
        (box.center_x, box.bottom),
        _fit_single_line(element.value, font, box.width + 24),
        font=font, fill=colour, anchor="ms",
    )


# --- Phase 2B primitives ---------------------------------------------------

def _draw_node(draw, element, config, style, alpha, box):
    """A circle, so a node never reads as an array cell.

    Same palette, different shape: shape carries the kind and colour
    carries the state, which keeps the two readable independently.
    """
    draw.ellipse(
        [box.x, box.y, box.right, box.bottom],
        fill=_rgba(style.fill, alpha),
        outline=_rgba(style.border, alpha),
        width=style.border_width,
    )
    font = _font(config.node_size)
    _draw_centred(
        draw, box, _fit_single_line(element.value, font, box.width - 16),
        font, _rgba(style.text, alpha),
    )

    # A node may link to another node. The connector is drawn from edge to
    # edge along the straight line between centres, so it never crosses
    # into either circle.
    if element.target_box is not None:
        _draw_node_link(draw, box, element.target_box, style, alpha)


def _draw_node_link(draw, source, target, style, alpha) -> None:
    """A straight connector between two circles, stopping at their edges."""
    from math import hypot

    dx = target.center_x - source.center_x
    dy = target.center_y - source.center_y
    distance = hypot(dx, dy)
    if distance < 1:
        return

    ux, uy = dx / distance, dy / distance
    start = (
        source.center_x + ux * source.width / 2,
        source.center_y + uy * source.height / 2,
    )
    end = (
        target.center_x - ux * (target.width / 2 + 9),
        target.center_y - uy * (target.height / 2 + 9),
    )
    colour = _rgba(style.border, alpha)
    draw.line([start, end], fill=colour, width=2)

    # A small head, perpendicular to the line, so direction is visible.
    half = 7
    px, py = -uy, ux
    tip = (end[0] + ux * 9, end[1] + uy * 9)
    draw.polygon(
        [
            tip,
            (end[0] + px * half, end[1] + py * half),
            (end[0] - px * half, end[1] - py * half),
        ],
        fill=colour,
    )


def _draw_stack(draw, element, config, style, alpha, box):
    """One item of a pile. Layout decided which height it sits at."""
    draw.rounded_rectangle(
        [box.x, box.y, box.right, box.bottom],
        radius=4,
        fill=_rgba(style.fill, alpha),
        outline=_rgba(style.border, alpha),
        width=style.border_width,
    )
    font = _font(config.stack_size)
    _draw_centred(
        draw, box, _fit_single_line(element.value, font, box.width - 20),
        font, _rgba(style.text, alpha),
    )


def _draw_code(draw, element, config, style, alpha, box):
    """A listing in a panel, line breaks preserved and overflow clipped.

    Monospaced where one is available, because alignment is most of what
    makes code readable. No highlighting: that would mean parsing a
    language the renderer was never told, and guessing wrong is worse
    than plain text.
    """
    draw.rounded_rectangle(
        [box.x, box.y, box.right, box.bottom],
        radius=6,
        fill=_rgba(SURFACE if style.fill == BACKGROUND else style.fill, alpha),
        outline=_rgba(style.border, alpha),
        width=style.border_width,
    )

    font = _mono_font(config.code_size)
    usable = box.width - 2 * config.code_padding
    top = box.y + config.code_padding

    for index, line in enumerate(code_lines(element.value, config)):
        draw.text(
            (box.x + config.code_padding, top + index * config.code_line_height),
            _fit_single_line(line, font, usable),
            font=font, fill=_rgba(style.text, alpha), anchor="la",
        )


def _draw_group(draw, element, config, style, alpha, box):
    """An outlined region with its name in the top-left.

    Drawn as an outline with no fill so it frames its contents instead of
    hiding them, and behind everything else — DRAW_ORDER puts it first.
    """
    draw.rounded_rectangle(
        [box.x, box.y, box.right, box.bottom],
        radius=10,
        fill=None,
        outline=_rgba(style.border, alpha * 0.8),
        width=max(1, style.border_width),
    )
    font = _font(config.group_size)
    draw.text(
        (box.x + 12, box.y + 6),
        _fit_single_line(element.value, font, box.width - 24),
        font=font, fill=_rgba(style.border, alpha), anchor="la",
    )


# One dispatch point. A new primitive is a function plus an entry here;
# nothing in the rendering loop has to change.
DRAWERS: dict[str, Callable] = {
    "array": _draw_array,
    "text": _draw_text,
    "label": _draw_label,
    "pointer": _draw_pointer,
    "arrow": _draw_arrow,
    "node": _draw_node,
    "stack": _draw_stack,
    "code": _draw_code,
    "group": _draw_group,
}


def _draw_element(
    draw: ImageDraw.ImageDraw,
    element: PlacedElement,
    config: VideoRenderConfig,
    opacity: float,
    style: StateStyle | None = None,
) -> None:
    """Draw one placed element at the given opacity.

    `opacity` is the transition's, multiplied by the state's own: a muted
    element that is also fading out is fainter than either alone.

    `style` overrides the element's own during a transition, when the
    style is being interpolated between two states.
    """
    style = style or STATE_STYLES[element.state]
    drawer = DRAWERS.get(element.kind)
    if drawer is None:
        raise UnsupportedElementKind(
            f"{element.kind!r} reached the renderer with no drawer "
            f"registered; known kinds are {sorted(DRAWERS)}"
        )

    box = Box(element.box.x, element.box.y + style.lift,
              element.box.width, element.box.height)
    drawer(draw, element, config, style, opacity * style.opacity, box)


# --------------------------------------------------------------------------
# drawing one frame
# --------------------------------------------------------------------------

def _draw_chrome(
    canvas: Image.Image, title: str, config: VideoRenderConfig
) -> None:
    """The parts that never change: background, title, caption rule."""
    draw = ImageDraw.Draw(canvas)
    draw.rectangle([0, 0, config.width, config.height], fill=BACKGROUND)

    font = _font(config.title_size)
    draw.text(
        (config.margin, config.title_band_height // 2),
        _fit_single_line(title, font, config.width - 2 * config.margin),
        font=font, fill=TEXT_FAINT, anchor="lm",
    )

    rule_y = config.stage_bottom()
    draw.line(
        [(config.margin, rule_y), (config.width - config.margin, rule_y)],
        fill=(35, 41, 50), width=1,
    )


def _draw_caption(
    canvas: Image.Image,
    caption: str,
    emphasis: str,
    config: VideoRenderConfig,
    opacity: float,
) -> None:
    """The on-screen teaching text.

    The caption, not the narration: narration is written to be heard and
    is used here only to pace the scene. Putting it on screen would give
    the learner a paragraph to read under a diagram they are supposed to
    be watching.
    """
    if not caption.strip() or opacity <= 0:
        return

    size = config.caption_key_size if emphasis == "key" else config.caption_size
    font = _font(size)
    max_width = config.width - 2 * config.margin
    lines = wrap_text(caption, font, max_width)
    if not lines:
        return

    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    line_height = size + 10
    band_top = config.stage_bottom()
    block_height = len(lines) * line_height
    start_y = band_top + (config.caption_band_height - block_height) // 2 + line_height // 2

    colour = _rgba(TEXT if emphasis == "key" else TEXT_MUTED, opacity)
    for index, line in enumerate(lines):
        draw.text(
            (config.width // 2, start_y + index * line_height),
            line, font=font, fill=colour, anchor="mm",
        )

    if emphasis == "key":
        # A short accent rule, so a key scene reads as one without
        # needing a louder colour.
        rule_width = 64
        draw.line(
            [
                (config.width // 2 - rule_width // 2, band_top + 18),
                (config.width // 2 + rule_width // 2, band_top + 18),
            ],
            fill=_rgba(ACCENT_BRIGHT, opacity), width=3,
        )

    canvas.alpha_composite(layer)


def _in_draw_order(
    elements: list[tuple[PlacedElement, StateStyle | None]],
) -> list[tuple[PlacedElement, StateStyle | None]]:
    """Containers behind, annotations in front, everything else between.

    A stable sort, so two elements at the same depth keep the order the
    scene listed them in and the same lesson always draws identically.
    """
    return sorted(
        elements, key=lambda pair: DRAW_ORDER.get(pair[0].kind, 1)
    )


def _compose_frame(
    title: str,
    config: VideoRenderConfig,
    groups: list[tuple[list[tuple[PlacedElement, StateStyle | None]], float]],
    captions: list[tuple[str, str, float]],
) -> Image.Image:
    """One frame: chrome, then each element group at its own opacity.

    Groups exist so a transition can draw leaving elements at a falling
    opacity and arriving ones at a rising opacity in the same frame.
    Each group gets its own RGBA layer, which is what keeps overlapping
    shapes from compounding each other's alpha.

    Each element may carry an explicit style, which is how a persisting
    element is drawn part way between two states.
    """
    canvas = Image.new("RGBA", (config.width, config.height), (*BACKGROUND, 255))
    _draw_chrome(canvas, title, config)

    for elements, opacity in groups:
        if opacity <= 0 or not elements:
            continue
        layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        for element, style in _in_draw_order(elements):
            _draw_element(draw, element, config, opacity, style)
        canvas.alpha_composite(layer)

    for caption, emphasis, opacity in captions:
        _draw_caption(canvas, caption, emphasis, config, opacity)

    return canvas


def render_scene_frame(
    lesson_title: str,
    layout: SceneLayout,
    config: VideoRenderConfig,
) -> Image.Image:
    """A single settled frame of one scene. Useful on its own for tests."""
    return _compose_frame(
        lesson_title,
        config,
        groups=[([(element, None) for element in layout.elements], 1.0)],
        captions=[(layout.caption, layout.emphasis, 1.0)],
    )


def render_transition_frame(
    lesson_title: str,
    previous: SceneLayout,
    current: SceneLayout,
    diff: SceneDiff,
    progress: float,
    config: VideoRenderConfig,
) -> Image.Image:
    """One frame part way from `previous` to `current`.

    Identity decides what happens to each element, which is what the
    stable ids in the contract are for:

      leaving     in the previous scene only  -> fades out where it was
      entering    in the current scene only   -> fades in where it lands
      persisting  in both                     -> MOVES, as one solid
                                                 object, from the
                                                 geometry it had to the
                                                 geometry it is given

    A persisting element is drawn once, not twice. Its box is
    interpolated between the two placements and its style between the two
    states, so a cell that shifts along a row slides there while its
    highlight comes up, instead of one copy dissolving into another in a
    different place. That is the whole of Phase 2C: the id said it was
    the same object, so it is animated as one.
    """
    progress = max(0.0, min(1.0, progress))
    before, after = previous.by_id(), current.by_id()

    leaving = [(before[i], None) for i in diff.leaving if i in before]
    entering = [(after[i], None) for i in diff.entering if i in after]

    moving: list[tuple[PlacedElement, StateStyle | None]] = []
    for identity in diff.persisting:
        start, end = before.get(identity), after.get(identity)
        if start is None or end is None:  # pragma: no cover - diff guarantees
            continue
        moving.append((
            interpolate_placed(start, end, progress),
            interpolate_style(
                STATE_STYLES[start.state], STATE_STYLES[end.state], progress
            ),
        ))

    return _compose_frame(
        lesson_title,
        config,
        groups=[
            (leaving, 1.0 - progress),
            (moving, 1.0),
            (entering, progress),
        ],
        # Captions hand over rather than cross-fade. Both are centred
        # prose, so blending them superimposes two sentences into an
        # unreadable smear at the midpoint; going out over the first half
        # and in over the second leaves a clean instant with neither.
        # Shapes may safely overlap during a move — words may not.
        captions=[
            (previous.caption, previous.emphasis, max(0.0, 1.0 - progress * 2)),
            (current.caption, current.emphasis, max(0.0, progress * 2 - 1.0)),
        ],
    )


# --------------------------------------------------------------------------
# the frame sequence
# --------------------------------------------------------------------------

def iter_frames(
    lesson: VisualLesson,
    config: VideoRenderConfig,
    narration_seconds: dict[str, float] | None = None,
):
    """Yield every frame of the lesson, in order.

    Layout happens eagerly, here, before the generator is returned. That
    matters: laying out is what rejects an unsupported element kind, and
    inside a generator it would not run until the first frame was pulled
    — by which time the encoder is already open and a half-written file
    exists on disk. Failing at the call is what keeps a bad lesson from
    leaving anything behind.

    The frames themselves stay lazy, so a long lesson never holds more
    than one in memory.
    """
    layouts = layout_lesson(lesson, config)
    timeline = build_timeline(lesson, config, narration_seconds)
    return _generate_frames(lesson.title, layouts, timeline, config)


def _generate_frames(
    title: str,
    layouts: tuple[SceneLayout, ...],
    timeline,
    config: VideoRenderConfig,
):
    previous: SceneLayout | None = None

    for layout, timing in zip(layouts, timeline):
        diff = diff_scenes(previous, layout)

        if previous is not None and timing.fade_in_seconds > 0:
            fade_frames = config.frames_for(timing.fade_in_seconds)
            for step in range(fade_frames):
                yield render_transition_frame(
                    title, previous, layout, diff,
                    (step + 1) / fade_frames, config,
                )

        settled = render_scene_frame(title, layout, config)
        for _ in range(config.frames_for(timing.hold_seconds)):
            yield settled

        previous = layout


def frame_count(
    lesson: VisualLesson,
    config: VideoRenderConfig,
    narration_seconds: dict[str, float] | None = None,
) -> int:
    """How many frames the lesson will produce, without producing them."""
    return sum(
        config.frames_for(timing.hold_seconds)
        + (config.frames_for(timing.fade_in_seconds)
           if timing.fade_in_seconds > 0 else 0)
        for timing in build_timeline(lesson, config, narration_seconds)
    )


# --------------------------------------------------------------------------
# output location
# --------------------------------------------------------------------------

GENERATED_VIDEOS = Path(__file__).resolve().parents[2] / "generated_videos"

_MAX_SLUG = 60


def safe_slug(text: str) -> str:
    """A filename-safe stem derived from a title.

    Everything outside a small allowlist becomes a hyphen, so no part of
    a model-written title can become a path separator, a parent-directory
    hop, a drive letter or a shell character. A title that survives none
    of that falls back to a fixed name rather than an empty one.
    """
    kept = [
        character.lower() if character.isalnum() else "-"
        for character in text
    ]
    slug = "".join(kept).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug[:_MAX_SLUG].strip("-") or "lesson"


def default_output_path(lesson: VisualLesson) -> Path:
    """Where a lesson's video goes when the caller does not say.

    Derived from the title, never from a learner's prompt or a concept
    name taken verbatim, and always inside generated_videos.
    """
    return GENERATED_VIDEOS / f"{safe_slug(lesson.title)}.mp4"


# --------------------------------------------------------------------------
# the public entry point
# --------------------------------------------------------------------------

def render_visual_lesson(
    lesson: VisualLesson,
    output_path: str | Path | None = None,
    config: VideoRenderConfig | None = None,
    narration_seconds: dict[str, float] | None = None,
) -> str:
    """Render a validated VisualLesson to an MP4 and return its path.

    The lesson is validated first. A renderer is the wrong place to
    discover that a pointer names a target that does not exist, and
    drawing a lesson that was never checked would produce a video with a
    quietly missing arrow rather than an error.

    `config` exists so tests can render something tiny. It is not a way
    for a caller upstream of the renderer to choose how the video looks:
    nothing in the lesson can reach it.

    Raises:
        VisualLessonInvalid   the lesson does not satisfy its contract
        UnsupportedElementKind  it uses a kind this phase cannot draw
        RenderError           encoding failed
    """
    validate_visual_lesson(lesson)
    config = config or VideoRenderConfig()

    destination = Path(output_path) if output_path else default_output_path(lesson)
    destination.parent.mkdir(parents=True, exist_ok=True)

    # Imported here rather than at module scope so that importing this
    # service — which the layout tests do — does not require the encoder
    # to be installed.
    try:
        from imageio_ffmpeg import write_frames
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise RenderError(
            "imageio-ffmpeg is not installed, so no MP4 can be written. "
            "Install it with: pip install imageio-ffmpeg"
        ) from exc

    # Before the encoder is opened, so an unsupported element kind leaves
    # no file behind.
    frames = iter_frames(lesson, config, narration_seconds)

    writer = write_frames(
        str(destination),
        size=(config.width, config.height),
        fps=config.fps,
        codec="libx264",
        pix_fmt_in="rgb24",
        pix_fmt_out="yuv420p",
        macro_block_size=1,
        # Fixed so two runs of the same lesson encode identically.
        output_params=["-preset", "medium", "-crf", "20"],
    )

    try:
        writer.send(None)  # start the encoder
        for frame in frames:
            writer.send(frame.convert("RGB").tobytes())
    except Exception as exc:
        writer.close()
        # A half-encoded file is worse than none: it looks like a result.
        destination.unlink(missing_ok=True)
        raise RenderError(f"encoding {destination.name} failed: {exc}") from exc
    else:
        writer.close()

    if not destination.exists() or destination.stat().st_size == 0:
        raise RenderError(
            f"encoding produced no usable file at {destination}"
        )

    return str(destination)
