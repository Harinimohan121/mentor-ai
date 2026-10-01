"""Where things go and how long they stay: the geometry half of rendering.

Deliberately free of Pillow, ffmpeg and any I/O. Everything here is a
pure function from a validated VisualLesson to numbers, which is what
makes the hard parts of rendering testable without encoding a video:
layout, timing and scene-to-scene identity can all be checked by
comparing integers.

The configuration lives here rather than next to the encoder because
almost every value in it is a layout or timing decision; the encoder
reads three of them.

Nothing in this module is negotiable by the lesson. A VisualLesson says
that something is an array cell in the 'highlighted' state; this module
decides that means a 84-pixel box at x=412 with an accent border. That
boundary is the whole point of the Phase 1 contract.
"""

from dataclasses import dataclass, field, replace

from app.models.learning import LessonElement, LessonScene, VisualLesson

# Element kinds this renderer can draw. Every kind in the Phase 1
# contract is now implemented, so this is currently the whole vocabulary
# — but the check stays, because a kind reaching the renderer that it has
# no geometry for must fail loudly rather than be drawn as something it
# is not.
SUPPORTED_KINDS: frozenset[str] = frozenset(
    {
        "array", "text", "pointer", "label", "arrow",
        "group", "code", "stack", "node",
    }
)

# Bands are laid out down the stage in this order. Collections that read
# left-to-right come first, then vertical ones, then prose, so a scene
# mixing several kinds always stacks the same way.
_BAND_ORDER: tuple[str, ...] = ("array", "node", "stack", "code", "text")

# What is drawn on top of what. A group is a container, so it goes behind
# its contents; pointers and labels annotate, so they go in front.
DRAW_ORDER: dict[str, int] = {
    "group": 0,
    "array": 1, "node": 1, "stack": 1, "code": 1, "text": 1,
    "arrow": 2, "pointer": 2, "label": 2,
}


class UnsupportedElementKind(ValueError):
    """The lesson uses an element kind this renderer cannot draw yet."""


@dataclass(frozen=True)
class VideoRenderConfig:
    """Every number the renderer decides for itself.

    Frozen, so a render cannot quietly reconfigure itself part way
    through, and defaulted, so two renders of the same lesson agree
    without anyone passing anything.
    """

    # --- canvas ---------------------------------------------------------
    width: int = 1280
    height: int = 720
    fps: int = 30

    # --- timing ---------------------------------------------------------
    #
    # TEMPORARY DETERMINISTIC PACING HEURISTIC, NOT SPOKEN-AUDIO TIMING.
    #
    # There is no TTS in the system, so nothing here knows how long the
    # narration actually takes to say. What this does is give longer
    # narration more screen time in a way that is repeatable, so the
    # video is watchable and every render of the same lesson is
    # identical. When real narration audio exists, scene duration should
    # come from the audio and these constants should go.
    min_scene_seconds: float = 2.5
    max_scene_seconds: float = 10.0
    narration_chars_per_second: float = 15.0
    key_scene_bonus_seconds: float = 1.0
    # Long enough for movement between scenes to be seen as movement.
    # At 0.45s a cell sliding across a row was a blink; with easing, 0.8s
    # reads as the cell going somewhere.
    fade_seconds: float = 0.8

    # --- motion within a scene (see video_motion) ---------------------------
    # The first scene builds itself over this long, since it has no
    # transition to arrive through.
    reveal_seconds: float = 1.2
    # How long the ring from a newly focused element takes to spread.
    ping_seconds: float = 0.9
    # One cycle of the focus glow, and how many frames each drawn step of
    # it is held for. A slow glow drawn every other frame is visually
    # smooth and halves what has to be rendered and kept in memory.
    pulse_seconds: float = 1.6
    pulse_step_frames: int = 2
    # How far a pointer leans toward the element it points at.
    nudge_pixels: int = 5

    # --- layout ---------------------------------------------------------
    margin: int = 72
    title_band_height: int = 74
    caption_band_height: int = 168

    cell_width: int = 88
    cell_height: int = 88
    cell_gap: int = 14

    attachment_gap: int = 18
    attached_height: int = 34
    # Each further line of a wrapped annotation adds this much. A pointer
    # carrying 'low, high, mid' — which is how a real binary-search lesson
    # marks the cell where all three meet — used to be cut to 'low, hig…'
    # in a single line; it now wraps, and the rows below make room.
    attached_line_height: int = 24
    # Past this the last line is elided. Three lines of a name under a cell
    # is already a caption's job.
    max_annotation_lines: int = 3
    text_row_height: int = 52
    text_row_gap: int = 14

    # Phase 2B primitives.
    node_diameter: int = 76
    node_gap: int = 46
    # A node grows to hold its value, up to here, as a cell does. '99999'
    # was cut to '999…' inside a fixed 76-pixel circle.
    max_node_diameter: int = 124

    # Wide enough for a call frame like 'search(lo=3, hi=7)'. There is
    # plenty of unused width beside a centred pile, and a value cut to
    # 'search(lo=9, h…' says less than it could.
    stack_item_width: int = 300
    # And grows for a long frame, up to here, rather than eliding it.
    max_stack_item_width: int = 560
    stack_item_height: int = 44
    stack_item_gap: int = 6

    code_line_height: int = 30
    code_padding: int = 18
    # Twelve fits the stage at full size, and a listing worth showing in
    # a lesson is usually a whole short function. At eight, an eleven-
    # line binary search lost its last four lines to the marker.
    code_max_lines: int = 12
    code_width: int = 680

    group_padding: int = 22
    group_label_height: int = 26

    band_gap: int = 30
    # Clear space kept inside the stage at its top and bottom, so a full
    # scene does not sit flush against the title or the caption rule.
    stage_padding: int = 12
    # The widest an annotation's box may grow into free space beside it.
    max_annotation_width: int = 260

    # --- fitting ---------------------------------------------------------
    #
    # A row of cells used to be laid out at its natural size whatever the
    # count, so a twelve-value array breached the margin and a thirteen-
    # value one ran off the canvas entirely — which is exactly the shape a
    # binary-search lesson produces. A band that does not fit is now
    # scaled down until it does.
    #
    # These are the floors. Below them the content is too small to read,
    # and the honest answer is a smaller row rather than a wider canvas,
    # so scaling stops here and the surplus is dropped with a marker
    # instead of being drawn outside the frame.
    min_cell_width: int = 34
    min_node_diameter: int = 30
    min_stack_item_height: int = 16
    min_scale: float = 0.38

    # A cell grows to hold its value when there is room, up to here. An
    # array cell holding a word rather than a number is legitimate — a
    # lesson may show 'needle' or 'left half' in one — and a fixed
    # 88-pixel cell cut those to 'nee…'.
    max_cell_width: int = 230

    # How many lines a single text element may occupy before the rest is
    # elided. Measured, not assumed — see `layout_scene`.
    max_text_lines: int = 4

    # --- type sizes ------------------------------------------------------
    title_size: int = 24
    caption_size: int = 30
    caption_key_size: int = 34
    cell_size: int = 30
    text_size: int = 26
    attached_size: int = 20
    node_size: int = 26
    stack_size: int = 22
    code_size: int = 22
    group_size: int = 18

    def stage_top(self) -> int:
        """First y inside the drawing area, below the title band."""
        return self.title_band_height

    def stage_bottom(self) -> int:
        """Last y inside the drawing area, above the caption band."""
        return self.height - self.caption_band_height

    def frames_for(self, seconds: float) -> int:
        """Whole frames for a duration, never fewer than one."""
        return max(1, round(seconds * self.fps))

    def usable_width(self) -> int:
        """Horizontal room inside the margins."""
        return self.width - 2 * self.margin

    def stage_height(self) -> int:
        """Vertical room between the title and caption bands."""
        return self.stage_bottom() - self.stage_top()

    def text_line_height(self) -> int:
        """Baseline pitch for a wrapped block of prose."""
        return self.text_size + 8


@dataclass(frozen=True)
class Box:
    """A rectangle in canvas coordinates."""

    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def center_x(self) -> int:
        return self.x + self.width // 2

    @property
    def center_y(self) -> int:
        return self.y + self.height // 2


@dataclass(frozen=True)
class PlacedElement:
    """One lesson element, now with somewhere to be.

    `target_box` is resolved at layout time so the drawing code never has
    to look another element up: a pointer already knows the rectangle it
    is aiming at.

    `scale` is how much a band had to shrink to fit the frame. A row of
    six cells is drawn at 1.0; a row of twenty is drawn smaller, and the
    drawer scales its type by the same factor so the text stays in
    proportion to the box rather than overflowing it. Geometry only — it
    is not a state, not a style, and nothing in the lesson can set it.

    `lines` is the wrapped form of `value` for the kinds that need one,
    measured at layout time so the height reserved for a block of prose
    is the height it will actually draw in. Empty for everything else.
    """

    id: str
    kind: str
    value: str
    state: str
    box: Box
    target_box: Box | None = None
    scale: float = 1.0
    lines: tuple[str, ...] = ()
    # For an arrow: the x its head lands on, when that is not the shaft's
    # own x. Set when the words beside the shaft's start are too wide to
    # leave a straight channel, so the shaft angles in to the target.
    anchor_x: int | None = None


@dataclass(frozen=True)
class SceneLayout:
    """Everything in one scene, placed."""

    scene_id: str
    caption: str
    emphasis: str
    elements: tuple[PlacedElement, ...] = ()
    # Where the first band starts. Recorded so layout_lesson can line up
    # consecutive scenes that share content (see there).
    top: int = 0

    def by_id(self) -> dict[str, PlacedElement]:
        return {element.id: element for element in self.elements}


@dataclass(frozen=True)
class SceneDiff:
    """Which elements carried over, arrived, and left.

    Computed from ids, which is exactly what the Phase 1 contract
    promises them for: an id names one thing for the whole lesson, so the
    same id in consecutive scenes is the same thing and the renderer can
    keep it on screen instead of destroying and recreating it.
    """

    persisting: tuple[str, ...] = ()
    entering: tuple[str, ...] = ()
    leaving: tuple[str, ...] = ()


def diff_scenes(
    previous: SceneLayout | None, current: SceneLayout
) -> SceneDiff:
    """Compare two laid-out scenes by element identity.

    The first scene of a lesson has no predecessor, so everything in it
    is entering.

    Order is taken from the scenes themselves rather than from set
    arithmetic, so the result is stable between runs.
    """
    current_ids = [element.id for element in current.elements]
    if previous is None:
        return SceneDiff(entering=tuple(current_ids))

    previous_ids = [element.id for element in previous.elements]
    previous_set, current_set = set(previous_ids), set(current_ids)

    return SceneDiff(
        persisting=tuple(i for i in current_ids if i in previous_set),
        entering=tuple(i for i in current_ids if i not in previous_set),
        leaving=tuple(i for i in previous_ids if i not in current_set),
    )


# --------------------------------------------------------------------------
# timing
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class SceneTiming:
    """How long one scene holds, and how long the fade into it takes."""

    scene_id: str
    hold_seconds: float
    fade_in_seconds: float


def scene_duration(scene: LessonScene, config: VideoRenderConfig) -> float:
    """How long this scene should stay on screen.

    A TEMPORARY DETERMINISTIC HEURISTIC. See VideoRenderConfig: there is
    no TTS, so this is not and does not claim to be the time the
    narration takes to speak. It is a repeatable way to give a scene with
    more to say more time to say it.

        minimum + narration_length / chars_per_second (+ bonus if key)

    clamped to the configured range so one very long narration cannot
    produce a scene that outstays the whole lesson.
    """
    raw = config.min_scene_seconds + (
        len(scene.narration) / config.narration_chars_per_second
    )
    if scene.emphasis == "key":
        raw += config.key_scene_bonus_seconds

    return max(config.min_scene_seconds, min(config.max_scene_seconds, raw))


def build_timeline(
    lesson: VisualLesson,
    config: VideoRenderConfig,
    narration_seconds: dict[str, float] | None = None,
) -> tuple[SceneTiming, ...]:
    """The whole lesson as durations, in scene order.

    `narration_seconds` maps scene_id to the measured length of that
    scene's spoken narration. When it is supplied, a scene holds for as
    long as its narration actually takes — the character-count estimate
    was only ever a stand-in for this, and is used for a scene the
    mapping does not cover. A short line still gets the configured
    minimum, so a three-word scene is not a flash.

    The first scene has no fade in: there is nothing to fade from, and
    opening on a blank canvas would waste the viewer's first half second.
    """
    measured = narration_seconds or {}

    return tuple(
        SceneTiming(
            scene_id=scene.scene_id,
            hold_seconds=(
                max(config.min_scene_seconds, measured[scene.scene_id])
                if scene.scene_id in measured
                else scene_duration(scene, config)
            ),
            fade_in_seconds=0.0 if index == 0 else config.fade_seconds,
        )
        for index, scene in enumerate(lesson.scenes)
    )


def total_duration(
    lesson: VisualLesson,
    config: VideoRenderConfig,
    narration_seconds: dict[str, float] | None = None,
) -> float:
    """Wall-clock length of the finished video."""
    return sum(
        timing.hold_seconds + timing.fade_in_seconds
        for timing in build_timeline(lesson, config, narration_seconds)
    )


# --------------------------------------------------------------------------
# measurement
# --------------------------------------------------------------------------
#
# Layout needs to know how wide a string will draw, and this module
# deliberately cannot import Pillow — its whole value is that geometry is
# testable as arithmetic, with no font engine and no encoder anywhere
# near it.
#
# So the measurer is passed in. The renderer supplies one backed by the
# real font, which is what makes a reserved row exactly as tall as the
# text that lands in it. Without one, the estimate below is used: it is
# deterministic and close enough for a bounds test, and it is never what
# a real render uses.


def estimate_width(text: str, size: int) -> float:
    """Roughly how wide `text` draws at `size`, with no font available.

    An average advance of just over half the point size, which is about
    right for the sans faces in the candidate list. Only ever a fallback:
    a real render measures the glyphs it is actually going to draw.
    """
    return len(text) * size * 0.52


def wrap_to_width(text: str, size: int, max_width: int, measure=None) -> list[str]:
    """Greedy word wrap using whatever measurer is available.

    `measure` is a callable (text, size) -> width in pixels. The same
    algorithm the renderer uses, kept here so the number of lines a block
    needs is known while its height is still being decided rather than
    after the space for it has been committed.

    A single word wider than the line is left long rather than broken
    mid-word; the drawer truncates it visibly if it still does not fit.
    """
    measure = measure or estimate_width

    words = text.split()
    if not words:
        return []

    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if measure(candidate, size) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def fit_scale(natural: int, available: int, floor: float) -> float:
    """How much a band must shrink to fit, never below `floor`.

    Returns 1.0 when it already fits. The floor exists because there is a
    size below which shrinking stops helping and starts hiding: past it
    the band is trimmed instead, which at least leaves what remains
    readable.
    """
    if natural <= available or natural <= 0:
        return 1.0
    return max(floor, available / natural)


def clamp_box(box: "Box", config: VideoRenderConfig) -> "Box":
    """Pull a rectangle back inside the drawable stage.

    Applies to containers whose bounds are derived rather than chosen — a
    group takes its size from its children and can end up reaching above
    the title band or past the left margin, neither of which it asked
    for. Content boxes are fitted rather than clamped, because moving one
    would break the row it belongs to.
    """
    left = max(config.margin // 2, box.x)
    top = max(config.stage_top(), box.y)
    right = min(config.width - config.margin // 2, box.right)
    bottom = min(config.stage_bottom(), box.bottom)

    return Box(
        x=left,
        y=top,
        width=max(1, right - left),
        height=max(1, bottom - top),
    )


# --------------------------------------------------------------------------
# layout
# --------------------------------------------------------------------------

@dataclass
class _Cursor:
    """Vertical placement state while a scene is being laid out."""

    y: int
    rows: list[Box] = field(default_factory=list)


def fit_row(
    count: int, width: int, gap: int, minimum: int,
    config: VideoRenderConfig, squeeze: float = 1.0,
) -> tuple[int, int, float]:
    """Item size, gap and scale for a centred row that has to fit.

    Sized by integer floor rather than rounding. Rounding a scaled width
    up means the span computed from the result is wider than the span the
    scale was chosen for, which is how a twelve-cell row ended up two
    pixels inside its own margin — fitted, and still wrong.
    """
    if count <= 0:
        return width, gap, 1.0

    natural = count * width + (count - 1) * gap
    scale = min(
        squeeze, fit_scale(natural, config.usable_width(), config.min_scale)
    )

    sized = max(minimum, int(width * scale))
    spacing = max(2, int(gap * scale))

    # Floor can still leave the row a pixel or two over when the scale is
    # at its floor and the count is very high; trim the gap, then the
    # item, until the span genuinely fits.
    while count * sized + (count - 1) * spacing > config.usable_width():
        if spacing > 2:
            spacing -= 1
        elif sized > 8:
            sized -= 1
        else:
            break

    return sized, spacing, scale


def layout_array(
    elements: list[LessonElement], config: VideoRenderConfig, top: int
) -> list[Box]:
    """A horizontal row of equal cells, centred and fitted to the frame.

    Centred rather than left-aligned so an array that shrinks between
    scenes stays visually anchored instead of sliding to one side.

    Fitted, because a row of cells at their natural size stops fitting at
    twelve and leaves the canvas at thirteen — and a binary-search lesson
    routinely has more than that. The row is scaled down until its span
    is inside the margins, so the same code draws six values large and
    twenty values small rather than drawing twenty values half off the
    screen.
    """
    return array_boxes(len(elements), config, top)[0]


def cell_width_for(values, config: VideoRenderConfig, measure=None) -> int:
    """How wide a cell has to be to hold the widest value in the row.

    Never narrower than the configured cell and never wider than the
    cap, so a row of numbers looks exactly as it always did and a row of
    words stops being truncated for no reason. The row is still fitted to
    the frame afterwards — asking for more room does not mean getting it.
    """
    measure = measure or estimate_width
    widest = max(
        (measure(str(value), config.cell_size) for value in values), default=0
    )
    return int(min(config.max_cell_width, max(config.cell_width, widest + 22)))


def array_boxes(
    count: int, config: VideoRenderConfig, top: int, squeeze: float = 1.0,
    content_width: int | None = None,
) -> tuple[list[Box], float]:
    """The cells of a row, and the scale they were drawn at."""
    if count <= 0:
        return [], 1.0

    width, gap, scale = fit_row(
        count, max(config.cell_width, content_width or 0), config.cell_gap,
        config.min_cell_width, config, squeeze,
    )
    height = max(config.min_cell_width, int(config.cell_height * scale))

    span = count * width + (count - 1) * gap
    start = (config.width - span) // 2

    return [
        Box(x=start + index * (width + gap), y=top, width=width, height=height)
        for index in range(count)
    ], scale


def layout_text(config: VideoRenderConfig, top: int) -> Box:
    """A full-width row for a standalone block of text."""
    return Box(
        x=config.margin,
        y=top,
        width=config.width - 2 * config.margin,
        height=config.text_row_height,
    )


def layout_beside(
    target: Box, config: VideoRenderConfig, scale: float = 1.0
) -> Box:
    """A name set to the RIGHT of what it names, for a vertical pile.

    Under is the wrong side for a stack item: the space under it is
    occupied by the item below, so an annotation placed there is drawn
    over a neighbour. Beside it is empty, and reads as belonging to the
    row it is level with.
    """
    width = max(90, round((config.cell_width + config.cell_gap) * scale))
    gap = round(config.attachment_gap * scale)
    height = max(20, round(config.attached_height * scale))

    # Kept inside the frame even when the pile is wide.
    x = min(target.right + gap, config.width - config.margin // 2 - width)
    return Box(
        x=x,
        y=target.center_y - height // 2,
        width=width,
        height=height,
    )


def annotation_slots(attached: list[LessonElement]) -> dict[str, int]:
    """Which row under its target each annotation takes.

    Two annotations on one target used to be placed on top of each
    other: a label and an arrow on the same cell put the arrow's shaft
    straight through the label's word, and a `low` pointer and a `mid`
    label meeting on one cell — which is how a binary search ends —
    printed both names in the same place.

    Labels and pointers take rows 0, 1, 2… in the order the scene lists
    them. An arrow goes below all of them, and never higher than row 1,
    because its shaft needs a row of clear space to run up through.
    """
    slots: dict[str, int] = {}
    stacked: dict[str, int] = {}
    arrows: list[LessonElement] = []

    for element in attached:
        if not element.target_id:
            continue
        if element.kind == "arrow":
            arrows.append(element)
            continue
        row = stacked.get(element.target_id, 0)
        slots[element.id] = row
        stacked[element.target_id] = row + 1

    for element in arrows:
        row = max(1, stacked.get(element.target_id, 0))
        slots[element.id] = row
        stacked[element.target_id] = row + 1

    return slots


def annotation_width(
    target: Box, config: VideoRenderConfig, scale: float = 1.0
) -> int:
    """How wide an annotation under `target` may be without meeting its neighbour's.

    One cell pitch: the target's own width plus the gap to the next. Two
    adjacent cells' annotations are exactly one pitch apart, so at this
    width they meet and never overlap. A wide target — a text row, a code
    panel — offers correspondingly more.

    The pointer used to get only the cell's own width, 88 pixels, which is
    where 'low, high, mid' lost its last word.
    """
    pitch = round((config.cell_width + config.cell_gap) * scale)
    return max(pitch, target.width + round(config.cell_gap * scale))


def annotation_font_size(config: VideoRenderConfig, scale: float = 1.0) -> int:
    """The type size an annotation is drawn at. The drawers use the same."""
    return max(10, round(config.attached_size * scale))


def annotation_lines(
    value: str,
    width: int,
    config: VideoRenderConfig,
    measure=None,
    scale: float = 1.0,
    max_lines: int | None = None,
) -> list[str]:
    """An annotation's text, wrapped to its width with the real font.

    Wrapped rather than truncated: meaningful words are never dropped to
    keep an annotation on one line. Only past `max_lines` is the rest
    elided, visibly, with the ellipsis on the last line kept.
    """
    cap = max_lines or config.max_annotation_lines
    size = annotation_font_size(config, scale)
    lines = wrap_to_width(value, size, max(1, width - 6), measure) or [""]
    if len(lines) <= cap:
        return lines
    kept = lines[: cap - 1]
    kept.append(f"{lines[cap - 1]} …")
    return kept


def annotation_height(
    line_count: int, config: VideoRenderConfig, scale: float = 1.0
) -> int:
    """The height of an annotation box holding this many lines."""
    first = round(config.attached_height * scale)
    more = max(12, round(config.attached_line_height * scale))
    return first + max(0, line_count - 1) * more


def arrow_channel(target_width: int) -> tuple[int, int]:
    """Where an arrow's shaft runs when words already hang under its target.

    Returns (shift, text_width): the shaft sits `shift` pixels right of the
    target's centre, and the words beside it are wrapped to at most
    `text_width` so they end short of it. The head stays on the target.

    Both come from one number so they cannot disagree. The shaft used to
    be offset by a fixed third of the cell, which cleared a one-word label
    and ran straight through a pointer wrapped to 'low, high,'.
    """
    half = target_width // 2
    shift = max(6, half - 8)
    text_width = max(24, 2 * (shift - 6))
    return shift, text_width


def _shares_with_arrow(element: LessonElement, attached: list[LessonElement]) -> bool:
    """A label or pointer whose target also carries an arrow."""
    return element.kind in ("label", "pointer") and any(
        other.kind == "arrow" and other.target_id == element.target_id
        for other in attached
    )


def _arrow_shares(element: LessonElement, attached: list[LessonElement]) -> bool:
    """An arrow whose target also carries a label or pointer."""
    return element.kind == "arrow" and any(
        other.target_id == element.target_id
        and other.kind in ("label", "pointer")
        for other in attached
    )


def annotation_wrap_width(
    element: LessonElement,
    attached: list[LessonElement],
    width: int,
    target_width: int,
) -> int:
    """The width an annotation's words may use, leaving an arrow its channel."""
    if _shares_with_arrow(element, attached):
        _, text_width = arrow_channel(target_width)
        # annotation_lines keeps 6 pixels of air; give it that back.
        return min(width, text_width + 6)
    return width


def _free_annotation_width(
    element: LessonElement,
    target: "PlacedElement",
    placed: dict,
    annotated: set,
    config: VideoRenderConfig,
    measure=None,
) -> int:
    """How wide an annotation's box can be, given what is beside it.

    At least one cell pitch. Wider when its words need it and the room is
    free: the box may reach halfway to the nearest element in the same
    row that ALSO carries an annotation — an unannotated neighbour has
    nothing under it to collide with — and never past the frame margins.
    Symmetric about the target, so the words stay centred under it.

    A long label used to be held to one pitch however empty the row
    around it was, and was cut after three lines.
    """
    scale = target.scale
    pitch_width = annotation_width(target.box, config, scale)
    centre = target.box.center_x

    left = centre - config.margin // 2
    right = config.width - config.margin // 2 - centre
    for other in placed.values():
        if (
            other.id == target.id
            or other.id not in annotated
            or other.kind != target.kind
            or other.box.y != target.box.y
        ):
            continue
        gap = abs(other.box.center_x - centre) // 2
        if other.box.center_x < centre:
            left = min(left, gap)
        else:
            right = min(right, gap)
    allowed = 2 * max(0, min(left, right))

    size = annotation_font_size(config, scale)
    need = round((measure or estimate_width)(element.value, size)) + 8
    wanted = max(pitch_width, min(need, config.max_annotation_width))
    return max(1, min(allowed, wanted)) if allowed else pitch_width


def _clear_of_neighbours(box: Box, members: list[Box], others: list[Box]) -> Box:
    """Pull a group's sides in so they stop short of things not in it.

    A group around part of a row used to be padded straight into the
    next cell: its outline ran through a value that was not a member.
    Each side stops halfway between the members and the nearest
    non-member it would otherwise cross. Only sides, and only for things
    wholly to one side of the members; a non-member in the middle of the
    members cannot be excluded by a rectangle, and is left as it is.
    """
    if not members:
        return box
    left, right = box.x, box.right
    lo = min(m.x for m in members)
    hi = max(m.right for m in members)
    top, bottom = box.y, box.bottom
    for other in others:
        if other.bottom <= top or other.y >= bottom:
            continue
        if other.right <= lo and other.right > left:
            left = min(lo - 2, (other.right + lo + 1) // 2)
        elif other.x >= hi and other.x < right:
            right = max(hi + 2, (other.x + hi) // 2)
    return Box(left, box.y, max(1, right - left), box.height)


def annotation_offsets(
    attached: list[LessonElement],
    heights: dict[str, int],
    arrow_floor: int,
) -> dict[str, int]:
    """How far below its target's first row each annotation starts, in pixels.

    The same order annotation_slots gives — labels and pointers first, in
    the order the scene lists them, arrows below all of them — but stacked
    by each one's real height instead of fixed rows, so a wrapped pointer
    pushes the next one down by exactly the lines it took.
    """
    offsets: dict[str, int] = {}
    stacked: dict[str, int] = {}
    arrows: list[LessonElement] = []

    for element in attached:
        if not element.target_id:
            continue
        if element.kind == "arrow":
            arrows.append(element)
            continue
        at = stacked.get(element.target_id, 0)
        offsets[element.id] = at
        stacked[element.target_id] = at + heights.get(element.id, 0)

    for element in arrows:
        at = max(arrow_floor, stacked.get(element.target_id, 0))
        offsets[element.id] = at
        stacked[element.target_id] = at + heights.get(element.id, 0)

    return offsets


def annotation_depth(
    attached: list[LessonElement], config: VideoRenderConfig, measure=None
) -> int:
    """The tallest stack of annotations under any one target, at full size.

    Measured with the narrowest width an annotation can get at full size
    — one cell pitch — so the space reserved is never less than what the
    placement pass will use.
    """
    heights = {
        element.id: annotation_height(
            len(annotation_lines(
                element.value, _reserve_wrap(element, attached, config),
                config, measure)),
            config,
        )
        for element in attached
        if element.target_id
    }
    offsets = annotation_offsets(attached, heights, config.attached_height)
    return max(
        (offsets[i] + heights[i] for i in offsets),
        default=config.attached_height,
    )


def _reserve_width(config: VideoRenderConfig) -> int:
    return config.cell_width + config.cell_gap


def _reserve_wrap(
    element: LessonElement, attached: list[LessonElement], config: VideoRenderConfig
) -> int:
    """The narrowest wrap width this annotation can get at full size."""
    return annotation_wrap_width(
        element, attached, _reserve_width(config), config.cell_width
    )


def annotation_rows(attached: list[LessonElement]) -> int:
    """The deepest stack of annotation rows under any one target."""
    slots = annotation_slots(attached)
    return max((row + 1 for row in slots.values()), default=0)


def layout_label(
    target: Box, config: VideoRenderConfig, scale: float = 1.0, slot: int = 0
) -> Box:
    """A short name sitting under whatever it names, in its own row."""
    width = max(target.width, round((config.cell_width + config.cell_gap) * scale))
    attached = round(config.attached_height * scale)
    return Box(
        x=target.center_x - width // 2,
        y=target.bottom + round(config.attachment_gap * scale) + slot * attached,
        width=width,
        height=attached,
    )


def layout_pointer(
    target: Box, config: VideoRenderConfig, scale: float = 1.0, slot: int = 0
) -> Box:
    """A marker under its target, aimed up at it.

    Under rather than over: an array row has the caption below it and
    empty space above, so pointing up from beneath keeps the mark and the
    thing it marks in the same glance.
    """
    width = max(target.width, round(config.cell_width * scale))
    attached = round(config.attached_height * scale)
    return Box(
        x=target.center_x - width // 2,
        y=target.bottom + round(config.attachment_gap * scale) + slot * attached,
        width=width,
        height=attached,
    )


def layout_arrow(
    target: Box, config: VideoRenderConfig, scale: float = 1.0,
    slot: int = 1, beside: bool = False,
) -> Box:
    """A connector anchored just beneath what it points at.

    An arrow in this contract carries ONE reference — target_id — so it
    annotates a single element rather than joining two. It is therefore
    placed locally, like a label, and draws a short connector upward.

    It used to be anchored to a full-width row further down the stage,
    which drew a long diagonal across whatever lay between; with more
    kinds on screen that line now crosses stacks and code blocks. A join
    between two things that both have positions is what a node's
    target_id already expresses, and the node drawer draws it edge to
    edge.
    """
    width = max(target.width, round((config.cell_width + config.cell_gap) * scale))
    attached = round(config.attached_height * scale)

    # When the target already carries a label or pointer, the shaft is
    # moved off the centre line so it does not run through their words.
    # A third of the target's width keeps the head on the target itself.
    shift = target.width // 3 if beside else 0
    return Box(
        x=target.center_x + shift - width // 2,
        y=target.bottom + round(config.attachment_gap * scale) + slot * attached,
        width=width,
        height=attached,
    )


def layout_nodes(
    count: int, config: VideoRenderConfig, top: int
) -> list[Box]:
    """A centred horizontal row of equal circles, fitted to the frame.

    Laid out like an array because that is how a linked list, a level of
    a tree or a path through a graph reads; the difference between a node
    and an array cell is its shape, which is the renderer's business.

    Fitted for the same reason a row of cells is: eleven circles at their
    natural diameter already reach past both edges.
    """
    return node_boxes(count, config, top)[0]


def node_diameter_for(values, config: VideoRenderConfig, measure=None) -> int:
    """How wide a node has to be to hold the widest value in its row."""
    measure = measure or estimate_width
    widest = max(
        (measure(str(value), config.node_size) for value in values), default=0
    )
    return int(min(config.max_node_diameter, max(config.node_diameter, widest + 24)))


def stack_width_for(values, config: VideoRenderConfig, measure=None) -> int:
    """How wide a pile has to be for its longest frame to be read whole."""
    measure = measure or estimate_width
    widest = max(
        (measure(str(value), config.stack_size) for value in values), default=0
    )
    return int(min(
        config.max_stack_item_width,
        config.usable_width(),
        max(config.stack_item_width, widest + 28),
    ))


def node_boxes(
    count: int, config: VideoRenderConfig, top: int, squeeze: float = 1.0,
    content_diameter: int | None = None,
) -> tuple[list[Box], float]:
    """The circles of a row, and the scale they were drawn at."""
    if count <= 0:
        return [], 1.0

    diameter, gap, scale = fit_row(
        count, max(config.node_diameter, content_diameter or 0), config.node_gap,
        config.min_node_diameter, config, squeeze,
    )

    span = count * diameter + (count - 1) * gap
    start = (config.width - span) // 2

    return [
        Box(
            x=start + index * (diameter + gap),
            y=top,
            width=diameter,
            height=diameter,
        )
        for index in range(count)
    ], scale


def layout_stack(
    count: int, config: VideoRenderConfig, top: int
) -> list[Box]:
    """A centred vertical pile, first item at the BOTTOM, fitted to the stage.

    A stack grows upward, so the elements are drawn in the order the
    lesson lists them with the first at the bottom and the last on top —
    list them in push order and the top of the stack is the top of the
    picture. This is a renderer convention, not something the contract
    states, and it is the one place here that reads an ordering into a
    list rather than taking it literally.

    Fitted vertically rather than horizontally: ten frames at their
    natural height already run under the caption, and fourteen fall off
    the bottom of the canvas.
    """
    return stack_boxes(count, config, top)[0]


def stack_boxes(
    count: int, config: VideoRenderConfig, top: int, squeeze: float = 1.0,
    content_width: int | None = None,
) -> tuple[list[Box], float]:
    """The items of a pile, and the scale they were drawn at.

    Measured against the whole stage rather than against the room left
    below `top`, so that the height computed while bands are being
    measured and the height produced while they are being placed are the
    same number. They were not, and a ten-item stack overflowed by
    exactly the distance the cursor had already travelled.
    """
    if count <= 0:
        return [], 1.0

    natural = (
        count * config.stack_item_height + (count - 1) * config.stack_item_gap
    )
    scale = min(
        squeeze, fit_scale(natural, config.stage_height(), config.min_scale)
    )

    height = max(config.min_stack_item_height, int(config.stack_item_height * scale))
    gap = max(2, int(config.stack_item_gap * scale))
    width = int(
        max(config.stack_item_width, content_width or 0) * max(scale, 0.75)
    )

    # The same last resort a row uses: once the floor binds, the scale no
    # longer predicts the height, so close the gaps and then the items
    # until the pile genuinely fits the stage. A twenty-one frame stack
    # overflowed by 24 pixels before this.
    while count * height + (count - 1) * gap > config.stage_height():
        if gap > 1:
            gap -= 1
        elif height > 10:
            height -= 1
        else:
            break

    x = (config.width - width) // 2
    pitch = height + gap

    return [
        Box(
            # index 0 sits at the bottom of the pile.
            x=x,
            y=top + (count - 1 - index) * pitch,
            width=width,
            height=height,
        )
        for index in range(count)
    ], scale


def code_lines(value: str, config: VideoRenderConfig) -> list[str]:
    """The lines of a code block, clipped deterministically.

    Line breaks in the value are preserved. A block longer than the
    configured maximum is truncated with a marker rather than allowed to
    run off the canvas or raise: a clipped listing is still readable, and
    a lesson is not the place to print a whole file.
    """
    lines = value.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if len(lines) <= config.code_max_lines:
        return lines

    kept = lines[: config.code_max_lines - 1]
    kept.append(f"… {len(lines) - len(kept)} more lines")
    return kept


def layout_code(
    value: str, config: VideoRenderConfig, top: int, squeeze: float = 1.0
) -> Box:
    """A centred block sized to the number of lines it holds."""
    line_height = max(14, int(config.code_line_height * squeeze))
    padding = max(6, int(config.code_padding * squeeze))
    height = len(code_lines(value, config)) * line_height + 2 * padding
    width = min(config.code_width, config.width - 2 * config.margin)
    return Box(x=(config.width - width) // 2, y=top, width=width, height=height)


def layout_group(children: list[Box], config: VideoRenderConfig) -> Box:
    """A container drawn around whatever declared it as their parent.

    Bounds come from the children, which is the only honest source: the
    contract gives a group a name and nothing else, and membership is
    expressed by children setting parent_id. Nothing is invented and no
    coordinate is asked of the lesson.

    Room is left at the top for the group's own label.
    """
    left = min(child.x for child in children) - config.group_padding
    right = max(child.right for child in children) + config.group_padding
    top = (
        min(child.y for child in children)
        - config.group_padding
        - config.group_label_height
    )
    bottom = max(child.bottom for child in children) + config.group_padding

    # Clamped, because none of those four numbers was chosen — they come
    # from wherever the children happened to land. A group around a wide
    # array reached past the left margin, and one around a tall stack
    # reached up into the title band; both were drawn there.
    return clamp_box(
        Box(x=left, y=top, width=right - left, height=bottom - top), config
    )


def layout_empty_group(config: VideoRenderConfig, top: int) -> Box:
    """A group nothing claims as a parent.

    Valid: a lesson may name a region before anything is in it. Drawn as
    a modest empty container rather than being skipped, so the name it
    carries still reaches the learner.
    """
    width = min(360, config.width - 2 * config.margin)
    return Box(
        x=(config.width - width) // 2,
        y=top,
        width=width,
        height=config.group_label_height + 2 * config.group_padding,
    )


# --------------------------------------------------------------------------
# interpolation — Phase 2C
# --------------------------------------------------------------------------

def lerp(start: float, end: float, progress: float) -> float:
    """Straight-line interpolation. No easing, no library, no surprises.

    The endpoints are returned exactly rather than computed, because
    `a + (b - a) * 1.0` is not reliably `b` in binary floating point —
    0.42 comes back as 0.41999999999999993. That matters here: the last
    frame of a transition must be indistinguishable from the first frame
    of the scene it lands on, and a value that is almost right is a frame
    that almost matches.
    """
    if progress <= 0.0:
        return start
    if progress >= 1.0:
        return end
    return start + (end - start) * progress


def lerp_box(start: Box, end: Box, progress: float) -> Box:
    """A rectangle part way between two others.

    Rounded to whole pixels, so a frame is never drawn at a fractional
    coordinate and the same progress always yields the same box.
    """
    return Box(
        x=round(lerp(start.x, end.x, progress)),
        y=round(lerp(start.y, end.y, progress)),
        width=round(lerp(start.width, end.width, progress)),
        height=round(lerp(start.height, end.height, progress)),
    )


def interpolate_placed(
    start: PlacedElement, end: PlacedElement, progress: float
) -> PlacedElement:
    """One element part way from where it was to where it is going.

    This is what makes an element that persists between scenes MOVE
    rather than dissolve. Identity has already been established by id;
    this is only the geometry between the two placements.

    `value` swaps at the halfway point instead of interpolating. Text
    cannot be averaged, and showing both at once reads as a smear, so a
    counter that changes flips once, cleanly.

    The state is taken from the end scene so the caller can blend the two
    styles itself; the element's own `state` field is not what drives
    colour during a transition.
    """
    progress = max(0.0, min(1.0, progress))

    target = None
    if start.target_box is not None and end.target_box is not None:
        target = lerp_box(start.target_box, end.target_box, progress)
    else:
        target = end.target_box if progress >= 0.5 else start.target_box

    # Scale and wrapped lines travel too. They used to be dropped here, so
    # a shrunk row was drawn at full size for the length of every
    # transition and snapped back when it ended, and prose lost the lines
    # layout had measured for it.
    return PlacedElement(
        id=end.id,
        kind=end.kind,
        value=end.value if progress >= 0.5 else start.value,
        state=end.state,
        box=lerp_box(start.box, end.box, progress),
        target_box=target,
        scale=lerp(start.scale, end.scale, progress),
        lines=end.lines if progress >= 0.5 else start.lines,
        anchor_x=(
            round(lerp(start.anchor_x, end.anchor_x, progress))
            if start.anchor_x is not None and end.anchor_x is not None
            else (end.anchor_x if progress >= 0.5 else start.anchor_x)
        ),
    )


def _fallback_row(config: VideoRenderConfig, cursor: _Cursor) -> Box:
    """Somewhere to put an attached element with nothing to attach to.

    A pointer or a label may have no target_id — the contract allows it,
    since target_id is optional — so it is laid out as a standalone row
    rather than dropped. Not a defect, just an element that names nothing.
    """
    box = layout_text(config, cursor.y)
    cursor.y = box.bottom + config.text_row_gap
    return box


def text_lines_for(
    value: str, config: VideoRenderConfig, measure=None
) -> list[str]:
    """The lines one text element will draw as, capped and elided.

    Measured rather than assumed. A text row used to be given a fixed 52
    pixels whatever it held, while the drawer wrapped to as many lines as
    the words needed — two lines overflowed the row by 16 pixels and a
    short paragraph by 50, straight over whatever the next band had been
    promised.

    Past the cap the remainder is replaced by a marker, so what is
    dropped is visible rather than silently painted over the band below.
    """
    lines = wrap_to_width(value, config.text_size, config.usable_width(), measure)
    if len(lines) <= config.max_text_lines:
        return lines

    kept = lines[: config.max_text_lines - 1]
    kept.append(f"{lines[config.max_text_lines - 1]} …")
    return kept


def text_row_height(
    value: str, config: VideoRenderConfig, measure=None, squeeze: float = 1.0
) -> int:
    """How tall a block of prose actually needs to be."""
    count = max(1, len(text_lines_for(value, config, measure)))
    line_height = max(16, int(config.text_line_height() * squeeze))
    return max(int(config.text_row_height * squeeze), count * line_height)


def _band_height(
    kind: str, elements: list[LessonElement], config: VideoRenderConfig,
    measure=None, squeeze: float = 1.0,
) -> int:
    """How tall one band of same-kind elements will be.

    The same numbers the placement pass uses, so the vertical centring
    decided here and the boxes produced there cannot disagree.
    """
    if not elements:
        return 0
    if kind == "array":
        boxes, _ = array_boxes(
            len(elements), config, 0, squeeze,
            cell_width_for([e.value for e in elements], config, measure),
        )
        return boxes[0].height
    if kind == "node":
        boxes, _ = node_boxes(
            len(elements), config, 0, squeeze,
            node_diameter_for([e.value for e in elements], config, measure),
        )
        return boxes[0].height
    if kind == "stack":
        boxes, _ = stack_boxes(
            len(elements), config, 0, squeeze,
            stack_width_for([e.value for e in elements], config, measure),
        )
        return max(box.bottom for box in boxes)
    if kind == "code":
        return sum(
            layout_code(e.value, config, 0, squeeze).height for e in elements
        ) + int(config.band_gap * squeeze) * (len(elements) - 1)
    return (
        sum(text_row_height(e.value, config, measure, squeeze) for e in elements)
        + (len(elements) - 1) * int(config.text_row_gap * squeeze)
    )


def resolve_attachments(elements) -> list[LessonElement]:
    """Annotations attached through parent_id, read as attached.

    A real Gemini lesson labelled two cells 'Index 0' and 'Index 6' by
    giving each label `parent_id` = the cell and no `target_id`. The
    contract uses parent_id for group membership, but a cell is not a
    group, so the only reading that means anything is "this label is
    about that cell". Laid out literally, both labels became unattached
    full-width rows under the diagram, far from the cells they name.

    Only for pointers, labels and arrows with no target of their own,
    whose parent is a real content element in the same scene. Anything
    already targeted, or parented by a group, is left exactly as it is.
    """
    by_id = {element.id: element for element in elements}
    resolved = []
    for element in elements:
        parent = by_id.get(element.parent_id) if element.parent_id else None
        if (
            element.kind in ("pointer", "label", "arrow")
            and not element.target_id
            and parent is not None
            and parent.kind not in ("group", "pointer", "label", "arrow")
        ):
            element = element.model_copy(
                update={"target_id": parent.id, "parent_id": None}
            )
        resolved.append(element)
    return resolved


def layout_scene(
    scene: LessonScene, config: VideoRenderConfig, measure=None,
    anchor: int | None = None,
) -> SceneLayout:
    """Place every element in one scene.

    Three passes, because each depends on the one before it:

      1. the free-standing kinds, in bands down the stage:
         array, node, stack, code, text
      2. pointers, labels and arrows, placed against their target
      3. groups, sized from whatever named them as parent

    The whole block of bands is centred vertically when it fits, so a
    sparse scene sits in the middle of the frame rather than clinging to
    the top. A scene dense enough to overflow starts at the top of the
    stage instead and may run under the caption; that is a limit of a
    fixed canvas, and the alternative — silently shrinking everything —
    would make two scenes of the same lesson draw at different scales.

    `measure` is a callable (text, size) -> pixel width, supplied by the
    renderer so prose can be wrapped against the font it will really be
    drawn in. Without one a deterministic estimate is used, which is
    enough for a bounds test and is never what a render uses.

    `anchor`, when given, is where the first band should start instead of
    the centred position — layout_lesson uses it to keep content that
    persists between scenes at one height. It is honoured only as far as
    the scene still fits: never above the stage, never so low that the
    content would pass the caption rule.

    Raises UnsupportedElementKind for a kind this renderer cannot draw,
    before anything is encoded, so an unsupported lesson fails in
    milliseconds rather than after a minute of rendering.
    """
    for element in scene.elements:
        if element.kind not in SUPPORTED_KINDS:
            raise UnsupportedElementKind(
                f"scene {scene.scene_id!r} element {element.id!r} is a "
                f"{element.kind!r}, which this renderer cannot draw yet; "
                f"supported kinds are {sorted(SUPPORTED_KINDS)}"
            )

    elements_in_scene = resolve_attachments(scene.elements)
    by_kind = {
        kind: [e for e in elements_in_scene if e.kind == kind]
        for kind in _BAND_ORDER
    }
    attached = [
        e for e in elements_in_scene if e.kind in ("pointer", "label", "arrow")
    ]
    groups = [e for e in elements_in_scene if e.kind == "group"]

    # Pointers, labels and arrows hang below whatever they point at, so
    # the band holding that thing needs clear space under it. Reserved
    # per band rather than once for the scene: an annotation on the array
    # must not push the stack down, and an annotation on the stack must
    # not leave a hole under the array.
    targeted = {e.target_id for e in attached if e.target_id}
    # As many rows as the most-annotated target needs: one for a lone
    # label, two for an arrow, more when several name the same thing.
    #
    # Measured in pixels from the wrapped text, not counted in rows: a
    # pointer whose name wraps to two lines needs a line more room, and
    # before this that line was drawn over whatever came next.
    reserve = config.attachment_gap + annotation_depth(attached, config, measure)
    # How many lines each annotation was given room for. Placement never
    # uses more, so what was reserved is always enough.
    reserved_lines = {
        element.id: len(annotation_lines(
            element.value, _reserve_wrap(element, attached, config),
            config, measure))
        for element in attached
        if element.target_id
    }
    # Annotations shrink with the band they hang from, but reserving the
    # unscaled depth costs only a little slack and never too little.

    bands = [(kind, by_kind[kind]) for kind in _BAND_ORDER if by_kind[kind]]

    # Each band reserves room for ITS annotations only. One depth for the
    # whole scene — the deepest stack under any target — used to be
    # reserved under every band with anything annotated, so a three-line
    # pointer on an array also left three lines of nothing under the
    # stack, and a crowded scene shrank to fit space it never used. A
    # stack reserves nothing: its annotations sit beside it.
    def reserve_for(kind: str, elements: list[LessonElement]) -> int:
        if kind == "stack":
            return 0
        ids = {e.id for e in elements}
        mine = [a for a in attached if a.target_id in ids]
        if not mine:
            return 0
        return config.attachment_gap + annotation_depth(mine, config, measure)

    band_reserve = {kind: reserve_for(kind, elements) for kind, elements in bands}
    del reserve, targeted

    # A group nothing claims still has a name to show, and needs a place
    # of its own: it used to be drawn wherever the cursor stopped, on top
    # of the groups and annotations above it.
    claimed = {e.parent_id for e in elements_in_scene if e.parent_id}
    empty_groups = [g for g in groups if g.id not in claimed]
    empty_group_height = config.group_label_height + 2 * config.group_padding

    # A group reaches above its topmost child by its own padding and
    # label. Budgeting for that here is what stops a centred scene from
    # pushing the group's outline up into the title band — where it used
    # to be drawn, over the lesson title.
    group_headroom = (
        config.group_padding + config.group_label_height if groups else 0
    )

    def measured(squeeze: float) -> int:
        return (
            sum(
                _band_height(kind, elements, config, measure, squeeze)
                for kind, elements in bands
            )
            + sum(band_reserve.values())
            + int(config.band_gap * squeeze) * max(0, len(bands) - 1)
            + len(empty_groups)
            * (empty_group_height + (int(config.band_gap * squeeze) if bands else 0))
        )

    # Measure at full size, then, only if the scene is too tall for the
    # stage, shrink the whole of it by one factor and measure again.
    #
    # One factor for the scene rather than per band, because a scene that
    # squeezed only its array would change the relative sizes of things
    # the lesson put side by side. What this replaces is worse than
    # either: the content simply ran past the caption rule and off the
    # bottom of the frame.
    padding = config.stage_padding
    available = config.stage_height() - group_headroom - 2 * padding
    squeeze = fit_scale(measured(1.0), available, config.min_scale)

    # Then converge. A single ratio is not quite enough on its own,
    # because several of the sizes it scales have floors under them — a
    # code line will not go below 14 pixels, a cell not below its
    # minimum — so once a floor binds, the band stops shrinking in
    # proportion and the scene comes out a few pixels taller than the
    # ratio predicted. Stepping down until it genuinely fits is exact
    # where arithmetic alone is merely close.
    #
    # Bounded and deterministic: the same scene always converges to the
    # same factor in the same number of steps.
    for _ in range(40):
        if measured(squeeze) <= available or squeeze <= config.min_scale:
            break
        squeeze = max(config.min_scale, squeeze - 0.02)

    content_height = measured(squeeze)

    highest = config.stage_top() + padding + group_headroom
    lowest = highest + max(0, available - content_height)
    start = highest + max(0, (available - content_height) // 2)
    if anchor is not None:
        start = max(highest, min(anchor, lowest))
    cursor = _Cursor(y=start)

    placed: dict[str, PlacedElement] = {}

    def remember(
        element: LessonElement,
        box: Box,
        target: Box | None = None,
        scale: float = 1.0,
        lines: tuple[str, ...] = (),
    ):
        placed[element.id] = PlacedElement(
            id=element.id, kind=element.kind, value=element.value,
            state=element.state, box=box, target_box=target,
            scale=scale, lines=lines,
        )

    for index, (kind, elements) in enumerate(bands):
        if index:
            cursor.y += int(config.band_gap * squeeze)

        wrapped: list[tuple[str, ...]] = [() for _ in elements]
        scale = 1.0

        if kind == "array":
            boxes, scale = array_boxes(
                len(elements), config, cursor.y, squeeze,
                cell_width_for([e.value for e in elements], config, measure),
            )
        elif kind == "node":
            boxes, scale = node_boxes(
                len(elements), config, cursor.y, squeeze,
                node_diameter_for([e.value for e in elements], config, measure),
            )
        elif kind == "stack":
            boxes, scale = stack_boxes(
                len(elements), config, cursor.y, squeeze,
                stack_width_for([e.value for e in elements], config, measure),
            )
        elif kind == "code":
            boxes = []
            scale = squeeze
            top = cursor.y
            for element in elements:
                box = layout_code(element.value, config, top, squeeze)
                boxes.append(box)
                top = box.bottom + int(config.band_gap * squeeze)
        else:  # text
            boxes = []
            wrapped = []
            scale = squeeze
            top = cursor.y
            for element in elements:
                lines = text_lines_for(element.value, config, measure)
                box = Box(
                    x=config.margin,
                    y=top,
                    width=config.usable_width(),
                    height=text_row_height(
                        element.value, config, measure, squeeze
                    ),
                )
                boxes.append(box)
                wrapped.append(tuple(lines))
                top = box.bottom + int(config.text_row_gap * squeeze)

        for element, box, lines in zip(elements, boxes, wrapped):
            remember(element, box, scale=scale, lines=lines)

        cursor.y += (
            _band_height(kind, elements, config, measure, squeeze)
            + band_reserve[kind]
        )

    # A node may link to another node — a linked list, a tree edge. The
    # target is resolved once every free-standing element has a place, so
    # a node may point forward to one declared after it.
    for element in by_kind["node"]:
        if element.target_id and element.target_id in placed:
            placed[element.id] = replace(
                placed[element.id],
                target_box=placed[element.target_id].box,
            )

    # Attached elements need their target's box, so they come second.
    #
    # Wrapped first, stacked second: each annotation's lines decide its
    # height, and the heights decide where the next one under the same
    # target starts.
    wrapped_annotations: dict[str, tuple[str, ...]] = {}
    widths: dict[str, int] = {}
    heights: dict[str, int] = {}
    annotated = {e.target_id for e in attached if e.target_id in placed}
    for element in attached:
        target = placed.get(element.target_id) if element.target_id else None
        if target is None or target.kind == "stack":
            continue
        width = _free_annotation_width(
            element, target, placed, annotated, config, measure
        )
        lines = annotation_lines(
            element.value,
            annotation_wrap_width(element, attached, width, target.box.width),
            config, measure, target.scale,
            max_lines=reserved_lines.get(element.id),
        )
        widths[element.id] = width
        wrapped_annotations[element.id] = tuple(lines)
        heights[element.id] = annotation_height(len(lines), config, target.scale)

    # The floor for an arrow is one row: its shaft needs a row of clear
    # space to run up through. Taken at the smallest scale present so a
    # shrunk row's arrow is not pushed further down than it needs.
    offsets = annotation_offsets(
        attached, heights,
        arrow_floor=min(
            (round(config.attached_height * placed[e.target_id].scale)
             for e in attached if e.target_id in placed),
            default=config.attached_height,
        ),
    )

    for element in attached:
        target = placed.get(element.target_id) if element.target_id else None

        if target is None:
            box = _fallback_row(config, cursor)
            remember(element, box)
            continue

        # An annotation on a row that had to shrink shrinks with it,
        # rather than sitting at full size under a half-height cell.
        scale = target.scale

        # A pile has no free space beneath any of its items except the
        # bottom one, so an annotation on a stack goes beside it — where
        # there is room to the frame's edge, so it is given that room on
        # one line rather than wrapped into its neighbour's row.
        if target.kind == "stack":
            box = layout_beside(target.box, config, scale)
            room = config.width - config.margin // 2 - box.x
            size = annotation_font_size(config, scale)
            # As wide as the words, plus the pointer's mark, so the name
            # sits next to its item. It used to be widened to the frame's
            # edge with the words centred in it, 150 pixels away.
            mark = 22 if element.kind == "pointer" else 0
            need = round((measure or estimate_width)(element.value, size)) + 16 + mark
            box = Box(box.x, box.y, max(40, min(room, need)), box.height)
            remember(
                element, box, target.box, scale=scale,
                lines=tuple(annotation_lines(
                    element.value, box.width - mark, config, measure, scale,
                    max_lines=1)),
            )
            continue

        lines = wrapped_annotations[element.id]
        width = widths[element.id]
        top = (
            target.box.bottom
            + round(config.attachment_gap * scale)
            + offsets.get(element.id, 0)
        )
        shift = 0
        anchor_x = None
        if _arrow_shares(element, attached):
            # When the target already carries a label or pointer, the
            # shaft moves into the channel their wrapping left clear.
            shift, _ = arrow_channel(target.box.width)
            # A single word wider than the channel cannot wrap into it
            # ('current' under a 76-pixel node). Then the shaft starts
            # clear of the widest line and angles in, so its head still
            # lands on the target instead of the words.
            size = annotation_font_size(config, scale)
            widest = max(
                (
                    (measure or estimate_width)(line, size)
                    for other in attached
                    if other.target_id == element.target_id
                    and other.kind in ("label", "pointer")
                    for line in wrapped_annotations.get(other.id, ())
                ),
                default=0,
            )
            clear = int(widest / 2) + 8
            if clear > shift:
                shift = clear
                anchor_x = target.box.center_x + min(
                    arrow_channel(target.box.width)[0],
                    max(0, target.box.width // 2 - 6),
                )
        box = Box(
            # Centred on the target exactly: x + width // 2 is the
            # target's centre, whatever the parity of either width.
            x=target.box.center_x + shift - width // 2,
            y=top,
            width=width,
            height=heights[element.id],
        )
        remember(element, box, target.box, scale=scale, lines=lines)
        if anchor_x is not None:
            placed[element.id] = replace(placed[element.id], anchor_x=anchor_x)

    # Groups last: their bounds are whatever their children turned out to
    # occupy, which is only known once everything else is placed.
    for group in groups:
        children = [
            placed[element.id]
            for element in elements_in_scene
            if element.parent_id == group.id and element.id in placed
        ]
        # What points at a member belongs inside the frame with it. A
        # group drawn around an array used to end 22 pixels under the
        # cells — through the middle of the pointers hanging there.
        members = {child.id for child in children}
        children += [
            placed[element.id]
            for element in attached
            if element.target_id in members
            and element.id in placed
            and element.id not in members
        ]
        if not children:
            continue
        box = _clear_of_neighbours(
            layout_group([child.box for child in children], config),
            [child.box for child in children],
            [
                other.box for other in placed.values()
                if other.id not in {child.id for child in children}
                and other.kind != "group"
            ],
        )
        remember(group, box)

    # Empty groups below everything else, each in the room measured for it.
    if empty_groups:
        y = max((e.box.bottom for e in placed.values()), default=cursor.y)
        for group in empty_groups:
            if placed:
                y += int(config.band_gap * squeeze)
            box = layout_empty_group(config, y)
            remember(group, box)
            y = box.bottom

    # Emitted in the scene's own order so drawing order is stable.
    return SceneLayout(
        scene_id=scene.scene_id,
        caption=scene.caption,
        emphasis=scene.emphasis,
        elements=tuple(
            placed[element.id]
            for element in scene.elements
            if element.id in placed
        ),
        top=start,
    )


def layout_lesson(
    lesson: VisualLesson, config: VideoRenderConfig, measure=None
) -> tuple[SceneLayout, ...]:
    """Lay out every scene, in order, keeping shared content still.

    Each scene is centred on its own height, and that alone made content
    jump: in a real binary-search lesson the array sat 53 pixels higher
    in its last scene than in the three before it, only because that
    scene's pointer name wrapped to a second line. The same row of cells,
    shown four times, should not move unless the lesson moves it.

    So consecutive scenes that share content — any element id other than
    an annotation or a group — form a run, and every scene in a run
    starts at the run's highest start. The tallest scene decides; the
    shorter ones line up with it, and each still fits because it is
    shorter. A scene that shares nothing with its neighbour starts a new
    run and is centred on its own.
    """
    natural = [layout_scene(scene, config, measure) for scene in lesson.scenes]
    if len(natural) < 2:
        return tuple(natural)

    def content_ids(scene: LessonScene) -> set[str]:
        return {
            e.id for e in scene.elements
            if e.kind not in ("pointer", "label", "arrow", "group")
        }

    runs: list[list[int]] = [[0]]
    for index in range(1, len(lesson.scenes)):
        if content_ids(lesson.scenes[index]) & content_ids(lesson.scenes[index - 1]):
            runs[-1].append(index)
        else:
            runs.append([index])

    laid = list(natural)
    for run in runs:
        if len(run) < 2:
            continue
        top = min(natural[i].top for i in run)
        for i in run:
            if natural[i].top != top:
                laid[i] = layout_scene(lesson.scenes[i], config, measure, anchor=top)
    return tuple(laid)
