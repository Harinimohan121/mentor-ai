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
from app.services import video_motion
from app.services.video_motion import NO_EFFECT, Effect, ease, ease_out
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

# A white, print-like palette. Hard-coded on purpose: a lesson cannot
# choose a colour, and there is no field through which it could try.
#
# The video used to render on the frontend's dark tokens so the two
# looked like one product. White is the better choice for the artifact
# itself: a lesson video is watched in a lit room, embedded in a page,
# and often on a projector, where a dark frame loses most of its
# contrast. The interactive view stays dark; they are different surfaces.
#
# Every pair below is checked for contrast by a test rather than by eye.
# Nothing here is decorative — there are no gradients and no colour is
# chosen per element, because a state has to mean the same thing in
# every scene of every lesson.
BACKGROUND = (255, 255, 255)
SURFACE = (244, 246, 249)
BORDER = (150, 160, 176)
RULE = (218, 223, 231)
TEXT = (17, 22, 31)
TEXT_MUTED = (74, 84, 100)
# Dark enough for 4.5:1 on the muted fill — the first pass at this
# palette measured 3.8, which a test caught. Still clearly lighter
# than TEXT_MUTED, so a muted element still reads as the quiet one.
TEXT_FAINT = (100, 110, 126)

# The accent is darkened from the interface's indigo: #6D7CF7 reads well
# on near-black and washes out on white.
ACCENT = (58, 72, 204)
ACCENT_SOFT = (232, 235, 253)
ACCENT_BRIGHT = (44, 56, 176)
OK = (20, 122, 85)
OK_SOFT = (226, 244, 236)

# A muted element has to stay visible on white, where the old treatment
# — background-coloured fill at 42% — became invisible rather than
# de-emphasised.
MUTED_FILL = (247, 248, 250)
MUTED_BORDER = (186, 194, 207)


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
    "default": StateStyle(SURFACE, BORDER, TEXT, 2, 1.0, 0),
    "highlighted": StateStyle(ACCENT_SOFT, ACCENT, ACCENT_BRIGHT, 3, 1.0, -6),
    "active": StateStyle(OK_SOFT, OK, OK, 4, 1.0, -10),
    # Still drawn, still legible, plainly quieter. Opacity alone is what
    # made this disappear on a white ground: a faint element on black is
    # a grey shape, and on white it is nothing at all. The de-emphasis
    # now comes from the fill and the border being close to the page,
    # with the text still dark enough to read.
    "muted": StateStyle(MUTED_FILL, MUTED_BORDER, TEXT_FAINT, 1, 0.85, 0),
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


def measure_text(text: str, size: int) -> float:
    """How wide `text` draws at `size`, in the face that will draw it.

    Handed to the layout module, which cannot import a font engine and
    therefore cannot answer this for itself. It is what makes the height
    reserved for a block of prose the height that block actually needs —
    before the fix for that, layout reserved a fixed row and the drawer
    wrapped to however many lines the words wanted, straight over the
    band underneath.
    """
    return _font(size).getlength(text)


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

def _scaled(size: int, element, minimum: int = 11) -> int:
    """A type size in proportion to the box it is going into.

    A row of twenty cells is drawn small so that it fits the frame; type
    at its full size in a small cell is type that overflows the cell.
    The floor is the point below which shrinking stops helping.
    """
    return max(minimum, round(size * getattr(element, "scale", 1.0)))


def _draw_array(draw, element, config, style, alpha, box):
    draw.rounded_rectangle(
        [box.x, box.y, box.right, box.bottom],
        radius=max(3, round(8 * getattr(element, "scale", 1.0))),
        fill=_rgba(style.fill, alpha),
        outline=_rgba(style.border, alpha),
        width=style.border_width,
    )
    font = _font(_scaled(config.cell_size, element))
    _draw_centred(
        draw, box, _fit_single_line(element.value, font, box.width - 8),
        font, _rgba(style.text, alpha),
    )


def _draw_text(draw, element, config, style, alpha, box):
    """A block of prose, drawn in the lines layout already measured.

    The wrapped lines come from the placed element rather than being
    computed again here, so the block is drawn in exactly the space that
    was reserved for it. Recomputing was the bug: layout gave every text
    element one 52-pixel row and this function wrapped to as many lines
    as the words needed, so anything over one line was painted over the
    band below it.
    """
    size = _scaled(config.text_size, element, 14)
    font = _font(size)
    lines = list(element.lines) or wrap_text(element.value, font, box.width)
    if not lines:
        return

    line_height = max(16, round(config.text_line_height() * getattr(
        element, "scale", 1.0)))
    start_y = box.center_y - (len(lines) - 1) * line_height // 2
    for index, line in enumerate(lines):
        draw.text(
            (box.center_x, start_y + index * line_height),
            _fit_single_line(line, font, box.width),
            font=font, fill=_rgba(style.text, alpha), anchor="mm",
        )


def _annotation_lines(element, font, box) -> list[str]:
    """The lines an annotation draws: layout's, or one fitted line.

    Layout wraps annotation text with this same font, so `lines` is what
    should be drawn. The fallback is for an element placed without them
    (a pointer with no target), which keeps the old single-line fit.
    """
    lines = list(getattr(element, "lines", ()) or ())
    if lines:
        return [_fit_single_line(line, font, box.width) for line in lines]
    return [_fit_single_line(element.value, font, box.width)]


def _annotation_line_height(config, element) -> int:
    return max(12, round(config.attached_line_height * getattr(element, "scale", 1.0)))


def _draw_lines_up_from(draw, box, lines, baseline, line_height, font, colour):
    """Lines centred on the box, the LAST one sitting on `baseline`.

    How a pointer's and an arrow's names are set: the mark is above, the
    words hang under it, and extra lines grow the block downward from a
    first line that stays where a one-line name would put it.
    """
    first = baseline - (len(lines) - 1) * line_height
    for index, line in enumerate(lines):
        draw.text(
            (box.center_x, first + index * line_height),
            line, font=font, fill=colour, anchor="ms",
        )


def _draw_label(draw, element, config, style, alpha, box):
    font = _font(_scaled(config.attached_size, element, 10))
    lines = _annotation_lines(element, font, box)
    line_height = _annotation_line_height(config, element)
    # The label's own colour, not its border's: on white a border grey
    # light enough to frame a box is too light to read as words.
    # Centred as a block in its first row's position, growing downward,
    # so a one-line label sits exactly where it always did.
    first_row = config.attached_height * getattr(element, "scale", 1.0)
    top_centre = box.y + first_row / 2
    for index, line in enumerate(lines):
        draw.text(
            (box.center_x, round(top_centre + index * line_height)),
            line, font=font, fill=_rgba(TEXT_MUTED, alpha), anchor="mm",
        )
    target = element.target_box
    if target is None:
        return

    # A short tick joining the label to what it names, so the association
    # survives a crowded row. Drawn along whichever axis the label
    # actually sits on: a label beside a stack item used to get a
    # vertical tick, which ran straight through its own text.
    beside = box.x >= target.right or box.right <= target.x
    if beside:
        start_x, end_x = (
            (target.right + 2, box.x - 2) if box.x >= target.right
            else (box.right + 2, target.x - 2)
        )
        if end_x > start_x:
            draw.line(
                [(start_x, box.center_y), (end_x, box.center_y)],
                fill=_rgba(style.border, alpha), width=2,
            )
    elif (
        box.y - 2 > target.bottom + 2
        # Only from the first row. A label stacked lower would draw its
        # tick through the words of the annotation above it.
        and box.y - target.bottom <= config.attachment_gap + 4
    ):
        draw.line(
            [(box.center_x, target.bottom + 2), (box.center_x, box.y - 2)],
            fill=_rgba(style.border, alpha), width=2,
        )


def _draw_pointer(draw, element, config, style, alpha, box):
    """A triangle aimed at the target, with the pointer's name beneath it."""
    colour = _rgba(ACCENT, alpha)
    target = element.target_box
    if target is not None and box.x >= target.right:
        # Beside a stack item: aimed left at it, the name following on
        # the same line. Drawn as an upward tick under nothing, it read
        # as pointing at empty space.
        half = max(5, round(8 * getattr(element, "scale", 1.0)))
        tip = target.right + 3
        cy = box.center_y
        draw.polygon(
            [(tip, cy), (tip + 2 * half, cy - half), (tip + 2 * half, cy + half)],
            fill=colour,
        )
        font = _font(_scaled(config.attached_size, element, 10))
        text = _annotation_lines(element, font, box)[0]
        draw.text((tip + 2 * half + 6, cy), text, font=font, fill=colour, anchor="lm")
        return
    # Anchored to the target rather than to a fixed gap, so it still
    # meets what it points at when the row it hangs from has shrunk.
    tip_y = (
        element.target_box.bottom + 2 if element.target_box is not None
        else box.y + 2
    )
    half = max(5, round(9 * getattr(element, "scale", 1.0)))
    draw.polygon(
        [
            (box.center_x, tip_y),
            (box.center_x - half, tip_y + half + 2),
            (box.center_x + half, tip_y + half + 2),
        ],
        fill=colour,
    )
    font = _font(_scaled(config.attached_size, element, 10))
    # Wrapped by layout to the width it was given, never cut: 'low, high,
    # mid' used to be fitted to one 88-pixel line as 'low, hig…'.
    _draw_lines_up_from(
        draw, box, _annotation_lines(element, font, box), box.bottom - 2,
        _annotation_line_height(config, element), font, colour,
    )


def _draw_arrow(draw, element, config, style, alpha, box):
    """A shaft running up to the edge of the target, with a head on it."""
    colour = _rgba(ACCENT, alpha)

    if element.target_box is not None:
        head_y = element.target_box.bottom + 4
        half = max(5, round(7 * getattr(element, "scale", 1.0)))
        # Straight up, unless layout moved the shaft's start clear of wide
        # words beside it; then it angles in to where the head lands.
        head_x = getattr(element, "anchor_x", None)
        head_x = box.center_x if head_x is None else head_x
        draw.line(
            [(box.center_x, box.y), (head_x, head_y + half + 2)],
            fill=colour, width=2,
        )
        draw.polygon(
            [
                (head_x, head_y),
                (head_x - half, head_y + half + 2),
                (head_x + half, head_y + half + 2),
            ],
            fill=colour,
        )

    font = _font(_scaled(config.attached_size, element, 10))
    _draw_lines_up_from(
        draw, box, _annotation_lines(element, font, box), box.bottom,
        _annotation_line_height(config, element), font, colour,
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
    font = _font(_scaled(config.node_size, element))
    _draw_centred(
        draw, box, _fit_single_line(element.value, font, box.width - 10),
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
    font = _font(_scaled(config.stack_size, element, 10))
    _draw_centred(
        draw, box, _fit_single_line(element.value, font, box.width - 12),
        font, _rgba(style.text, alpha),
    )


def _draw_code(draw, element, config, style, alpha, box):
    """A listing in a panel, line breaks preserved and overflow clipped.

    Monospaced where one is available, because alignment is most of what
    makes code readable. No highlighting: that would mean parsing a
    language the renderer was never told, and guessing wrong is worse
    than plain text.
    """
    scale = getattr(element, "scale", 1.0)
    draw.rounded_rectangle(
        [box.x, box.y, box.right, box.bottom],
        radius=6,
        fill=_rgba(SURFACE if style.fill == BACKGROUND else style.fill, alpha),
        outline=_rgba(style.border, alpha),
        width=style.border_width,
    )

    font = _mono_font(_scaled(config.code_size, element, 10))
    padding = max(6, round(config.code_padding * scale))
    line_height = max(14, round(config.code_line_height * scale))
    usable = box.width - 2 * padding
    top = box.y + padding

    for index, line in enumerate(code_lines(element.value, config)):
        draw.text(
            (box.x + padding, top + index * line_height),
            _fit_single_line(line, font, usable),
            font=font, fill=_rgba(TEXT, alpha), anchor="la",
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
        outline=_rgba(style.border, alpha),
        width=max(1, style.border_width),
    )
    font = _font(config.group_size)
    draw.text(
        (box.x + 12, box.y + 6),
        _fit_single_line(element.value, font, box.width - 24),
        font=font, fill=_rgba(TEXT_MUTED, alpha), anchor="la",
    )


# One dispatch point. A new primitive is a function plus an entry here;
# nothing in the rendering loop has to change.
# The type size prose is drawn at, for measuring where its words end.
TEXT_SIZE_FOR_EXTENT = VideoRenderConfig().text_size

def _lift(element, style: StateStyle, config: VideoRenderConfig) -> int:
    """How far an element rises for emphasis, given what is around it.

    Annotations take none: they keep one baseline under their target.
    A stack item rises at most half the gap above it — an active frame
    used to rise ten pixels into a pile whose items are six apart, and
    was drawn over the frame above. Everything else rises as its state
    says.
    """
    if element.kind in ANNOTATION_KINDS:
        return 0
    if element.kind == "stack":
        gap = max(2, int(config.stack_item_gap * getattr(element, "scale", 1.0)))
        return max(style.lift, -(gap // 2))
    return style.lift


# The kinds that point at something else. They take no lift of their own.
ANNOTATION_KINDS = frozenset({"pointer", "label", "arrow"})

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

    # Lift is emphasis for the thing being pointed at, not for what points
    # at it. It used to apply to every kind, so a pointer whose own state
    # was 'active' had its name raised ten pixels while its tick stayed
    # anchored to the target — in a real binary-search lesson, 'mid' and
    # 'low' sat at different heights in the same row, and swapped heights
    # from one scene to the next. Annotations now keep one baseline.
    lift = _lift(element, style, config)
    box = Box(element.box.x, element.box.y + lift,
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
        fill=RULE, width=1,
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
    max_width = config.width - 2 * config.margin

    # Shrink until the wrapped block fits the band. A caption is one
    # sentence by contract, so this rarely does anything — but "rarely"
    # is not "never", and the alternative is a line of teaching text
    # drawn off the bottom of the frame.
    font = _font(size)
    lines = wrap_text(caption, font, max_width)
    while (
        size > 18
        and len(lines) * (size + 10) > config.caption_band_height - 16
    ):
        size -= 2
        font = _font(size)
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


def _with_motion(element: PlacedElement, effect: Effect) -> PlacedElement:
    """The element moved and trimmed as its effect says, ready to draw.

    Expressed as a change to geometry rather than a new drawer argument,
    so none of the nine drawers had to learn about animation. A pointer
    rising into place is its box and its target reference shifted
    together; an arrow part-drawn is an arrow whose target, for this
    frame, is only part of the way up its shaft.
    """
    if effect is NO_EFFECT:
        return element

    changed = element
    if effect.offset_y:
        shift = effect.offset_y
        changed = replace(
            changed,
            box=Box(changed.box.x, changed.box.y + shift,
                    changed.box.width, changed.box.height),
            target_box=(
                Box(changed.target_box.x, changed.target_box.y + shift,
                    changed.target_box.width, changed.target_box.height)
                if changed.target_box is not None else None
            ),
        )

    if changed.kind == "arrow" and effect.draw < 1.0 and changed.target_box is not None:
        target = changed.target_box
        reach = round(lerp(changed.box.y, target.bottom, effect.draw))
        anchor = changed.anchor_x
        changed = replace(
            changed,
            target_box=Box(target.x, reach - target.height, target.width, target.height),
            # An angled shaft part-drawn ends part of the way along its
            # own line, not straight above where it started.
            anchor_x=(
                round(lerp(changed.box.center_x, anchor, effect.draw))
                if anchor is not None else None
            ),
        )
    return changed


def _draw_attention(
    canvas: Image.Image,
    elements: list[PlacedElement],
    effects: dict[str, Effect],
) -> None:
    """The glow and the ring, drawn beneath the elements.

    Beneath, not on top: the ring spreads outward past neighbouring
    cells, and drawn over them it would overwrite their pixels with
    semi-transparent ones — holes in the cells next door. Underneath,
    the neighbours simply cover it and the ring shows in the gaps, which
    is where a spreading ring should be seen anyway.
    """
    live = [
        (element, effects[element.id]) for element in elements
        if element.id in effects
        and (effects[element.id].halo > 0 or effects[element.id].ping is not None)
    ]
    if not live:
        return

    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for element, effect in live:
        style = STATE_STYLES[element.state]
        colour = OK if element.state == "active" else ACCENT
        box = Box(element.box.x, element.box.y + _lift(element, style, VideoRenderConfig()),
                  element.box.width, element.box.height)
        if element.kind == "text":
            box = _text_extent(element, box)
        round_shape = element.kind == "node"

        if effect.halo > 0:
            spread = 3 + round(6 * effect.halo)
            _outline(draw, box, spread, round_shape,
                     _rgba(colour, 0.16 + 0.34 * effect.halo),
                     2 + round(3 * effect.halo))

        if effect.ping is not None:
            spread = 4 + round(34 * ease_out(effect.ping))
            _outline(draw, box, spread, round_shape,
                     _rgba(colour, 0.65 * (1.0 - effect.ping)), 3)

    canvas.alpha_composite(layer)


def _text_extent(element: PlacedElement, box: Box) -> Box:
    """The part of a text row the words actually occupy, plus a margin.

    A text element is laid out as a full-width row, which is right for
    wrapping and wrong for emphasis: its glow was drawn around all 1136
    pixels, so 'Target: 23' sat small in the middle of a frame-wide box.
    The glow now hugs the measured lines, centred as the drawer centres
    them.
    """
    size = _scaled(TEXT_SIZE_FOR_EXTENT, element, 14)
    font = _font(size)
    lines = list(element.lines) or [element.value]
    widest = max((font.getlength(line) for line in lines), default=0)
    width = min(box.width, round(widest) + 36)
    return Box(box.center_x - width // 2, box.y, width, box.height)


def _outline(draw, box: Box, spread: int, round_shape: bool, colour, width: int):
    rect = [box.x - spread, box.y - spread, box.right + spread, box.bottom + spread]
    if round_shape:
        draw.ellipse(rect, outline=colour, width=width)
    else:
        draw.rounded_rectangle(rect, radius=10 + spread // 2, outline=colour, width=width)


def _compose_frame(
    title: str,
    config: VideoRenderConfig,
    groups: list[tuple[list[tuple[PlacedElement, StateStyle | None]], float]],
    captions: list[tuple[str, str, float]],
    effects: dict[str, Effect] | None = None,
) -> Image.Image:
    """One frame: chrome, then each element group at its own opacity.

    Groups exist so a transition can draw leaving elements at a falling
    opacity and arriving ones at a rising opacity in the same frame.
    Each group gets its own RGBA layer, which is what keeps overlapping
    shapes from compounding each other's alpha.

    Each element may carry an explicit style, which is how a persisting
    element is drawn part way between two states — and an Effect, which
    is how it cascades in, leans toward its target or glows. With no
    effects this draws exactly what it always drew.
    """
    effects = effects or {}
    canvas = Image.new("RGBA", (config.width, config.height), (*BACKGROUND, 255))
    _draw_chrome(canvas, title, config)

    _draw_attention(
        canvas,
        [element for elements, _ in groups for element, _ in elements],
        effects,
    )

    for elements, opacity in groups:
        if opacity <= 0 or not elements:
            continue
        layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        for element, style in _in_draw_order(elements):
            effect = effects.get(element.id, NO_EFFECT)
            alpha = opacity * effect.alpha
            if alpha <= 0:
                continue
            _draw_element(draw, _with_motion(element, effect), config, alpha, style)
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


def render_hold_frame(
    lesson_title: str,
    layout: SceneLayout,
    previous: SceneLayout | None,
    frame: int,
    first: bool,
    config: VideoRenderConfig,
) -> Image.Image:
    """One frame of a scene while its narration plays.

    Not a still any more. The focused element glows, a newly focused one
    sends out a ring as its scene begins, pointers aimed at it lean in,
    and the opening scene builds itself on screen. When a scene has none
    of those — nothing highlighted, nothing new — this is exactly the
    settled frame.
    """
    return _compose_frame(
        lesson_title,
        config,
        groups=[([(element, None) for element in layout.elements], 1.0)],
        captions=[(layout.caption, layout.emphasis, 1.0)],
        effects=video_motion.hold_effects(layout, previous, frame, first, config),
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
    # Movement and colour ease in and out. A cell travelling at constant
    # speed and stopping dead reads as mechanical; one that accelerates
    # away and settles in reads as going somewhere on purpose.
    eased = ease(progress)
    before, after = previous.by_id(), current.by_id()

    leaving = [(before[i], None) for i in diff.leaving if i in before]
    entering = [(after[i], None) for i in diff.entering if i in after]

    moving: list[tuple[PlacedElement, StateStyle | None]] = []
    for identity in diff.persisting:
        start, end = before.get(identity), after.get(identity)
        if start is None or end is None:  # pragma: no cover - diff guarantees
            continue
        moving.append((
            interpolate_placed(start, end, eased),
            interpolate_style(
                STATE_STYLES[start.state], STATE_STYLES[end.state], eased
            ),
        ))

    # New elements arrive in turn rather than together, and a pointer or
    # arrow arrives by moving into place, not just by fading up.
    arrivals = video_motion.entrance(
        current, [element.id for element, _ in entering], progress
    )

    return _compose_frame(
        lesson_title,
        config,
        groups=[
            (leaving, 1.0 - eased),
            (moving, 1.0),
            (entering, 1.0),
        ],
        effects=arrivals,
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
    # Measured with the font the frames will really be drawn in, so the
    # room reserved for a block of prose is the room it needs.
    layouts = layout_lesson(lesson, config, measure_text)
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

        yield from _hold_frames(title, layout, previous, config,
                                config.frames_for(timing.hold_seconds))
        previous = layout


def _hold_frames(title, layout, previous, config, count):
    """Every frame of one scene's hold, drawing each distinct picture once.

    A hold is mostly a repeating glow, so frames that hold_phase says are
    the same picture are drawn once and handed out again. That keeps an
    animated ten-second hold close to the cost of the still frame it
    replaced, rather than three hundred frames drawn from scratch. The
    cache lives for one scene and is dropped when the scene ends.
    """
    first = previous is None
    settled = None
    cycle: dict[int, Image.Image] = {}

    for frame in range(count):
        phase = video_motion.hold_phase(layout, previous, frame, first, config)

        if phase[0] == "static":
            if settled is None:
                settled = render_scene_frame(title, layout, config)
            yield settled
        elif phase[0] == "cycle":
            step = phase[1]
            if step not in cycle:
                # Kept as RGB: a quarter smaller than RGBA, and the
                # encoder converts to RGB anyway.
                cycle[step] = render_hold_frame(
                    title, layout, previous, frame, first, config
                ).convert("RGB")
            yield cycle[step]
        else:
            yield render_hold_frame(title, layout, previous, frame, first, config)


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
