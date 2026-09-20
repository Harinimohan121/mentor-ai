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
    fade_seconds: float = 0.45

    # --- layout ---------------------------------------------------------
    margin: int = 72
    title_band_height: int = 74
    caption_band_height: int = 168

    cell_width: int = 88
    cell_height: int = 88
    cell_gap: int = 14

    attachment_gap: int = 18
    attached_height: int = 34
    text_row_height: int = 52
    text_row_gap: int = 14

    # Phase 2B primitives.
    node_diameter: int = 76
    node_gap: int = 46

    stack_item_width: int = 168
    stack_item_height: int = 44
    stack_item_gap: int = 6

    code_line_height: int = 30
    code_padding: int = 18
    code_max_lines: int = 8
    code_width: int = 680

    group_padding: int = 22
    group_label_height: int = 26

    band_gap: int = 30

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
    """

    id: str
    kind: str
    value: str
    state: str
    box: Box
    target_box: Box | None = None


@dataclass(frozen=True)
class SceneLayout:
    """Everything in one scene, placed."""

    scene_id: str
    caption: str
    emphasis: str
    elements: tuple[PlacedElement, ...] = ()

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
# layout
# --------------------------------------------------------------------------

@dataclass
class _Cursor:
    """Vertical placement state while a scene is being laid out."""

    y: int
    rows: list[Box] = field(default_factory=list)


def layout_array(
    elements: list[LessonElement], config: VideoRenderConfig, top: int
) -> list[Box]:
    """A horizontal row of equal cells, centred on the canvas.

    Centred rather than left-aligned so an array that shrinks between
    scenes stays visually anchored instead of sliding to one side.
    """
    if not elements:
        return []

    span = len(elements) * config.cell_width + (len(elements) - 1) * config.cell_gap
    start = (config.width - span) // 2

    return [
        Box(
            x=start + index * (config.cell_width + config.cell_gap),
            y=top,
            width=config.cell_width,
            height=config.cell_height,
        )
        for index in range(len(elements))
    ]


def layout_text(config: VideoRenderConfig, top: int) -> Box:
    """A full-width row for a standalone block of text."""
    return Box(
        x=config.margin,
        y=top,
        width=config.width - 2 * config.margin,
        height=config.text_row_height,
    )


def layout_label(target: Box, config: VideoRenderConfig) -> Box:
    """A short name sitting directly under whatever it names."""
    width = config.cell_width + config.cell_gap
    return Box(
        x=target.center_x - width // 2,
        y=target.bottom + config.attachment_gap,
        width=width,
        height=config.attached_height,
    )


def layout_pointer(target: Box, config: VideoRenderConfig) -> Box:
    """A marker under its target, aimed up at it.

    Under rather than over: an array row has the caption below it and
    empty space above, so pointing up from beneath keeps the mark and the
    thing it marks in the same glance.
    """
    width = config.cell_width
    return Box(
        x=target.center_x - width // 2,
        y=target.bottom + config.attachment_gap,
        width=width,
        height=config.attached_height,
    )


def layout_arrow(target: Box, config: VideoRenderConfig) -> Box:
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
    width = config.cell_width + config.cell_gap
    return Box(
        x=target.center_x - width // 2,
        y=target.bottom + config.attachment_gap + config.attached_height,
        width=width,
        height=config.attached_height,
    )


def layout_nodes(
    count: int, config: VideoRenderConfig, top: int
) -> list[Box]:
    """A centred horizontal row of equal circles.

    Laid out like an array because that is how a linked list, a level of
    a tree or a path through a graph reads; the difference between a node
    and an array cell is its shape, which is the renderer's business.
    """
    if count <= 0:
        return []

    span = count * config.node_diameter + (count - 1) * config.node_gap
    start = (config.width - span) // 2

    return [
        Box(
            x=start + index * (config.node_diameter + config.node_gap),
            y=top,
            width=config.node_diameter,
            height=config.node_diameter,
        )
        for index in range(count)
    ]


def layout_stack(
    count: int, config: VideoRenderConfig, top: int
) -> list[Box]:
    """A centred vertical pile, first item at the BOTTOM.

    A stack grows upward, so the elements are drawn in the order the
    lesson lists them with the first at the bottom and the last on top —
    list them in push order and the top of the stack is the top of the
    picture. This is a renderer convention, not something the contract
    states, and it is the one place here that reads an ordering into a
    list rather than taking it literally.
    """
    if count <= 0:
        return []

    x = (config.width - config.stack_item_width) // 2
    pitch = config.stack_item_height + config.stack_item_gap

    return [
        Box(
            # index 0 sits at the bottom of the pile.
            x=x,
            y=top + (count - 1 - index) * pitch,
            width=config.stack_item_width,
            height=config.stack_item_height,
        )
        for index in range(count)
    ]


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
    value: str, config: VideoRenderConfig, top: int
) -> Box:
    """A centred block sized to the number of lines it holds."""
    height = (
        len(code_lines(value, config)) * config.code_line_height
        + 2 * config.code_padding
    )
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

    return Box(x=left, y=top, width=right - left, height=bottom - top)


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

    return PlacedElement(
        id=end.id,
        kind=end.kind,
        value=end.value if progress >= 0.5 else start.value,
        state=end.state,
        box=lerp_box(start.box, end.box, progress),
        target_box=target,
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


def _band_height(
    kind: str, elements: list[LessonElement], config: VideoRenderConfig
) -> int:
    """How tall one band of same-kind elements will be."""
    if not elements:
        return 0
    if kind == "array":
        return config.cell_height
    if kind == "node":
        return config.node_diameter
    if kind == "stack":
        count = len(elements)
        return (
            count * config.stack_item_height
            + (count - 1) * config.stack_item_gap
        )
    if kind == "code":
        return sum(
            layout_code(element.value, config, 0).height for element in elements
        ) + config.band_gap * (len(elements) - 1)
    return (
        len(elements) * config.text_row_height
        + (len(elements) - 1) * config.text_row_gap
    )


def layout_scene(
    scene: LessonScene, config: VideoRenderConfig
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

    by_kind = {
        kind: [e for e in scene.elements if e.kind == kind]
        for kind in _BAND_ORDER
    }
    attached = [
        e for e in scene.elements if e.kind in ("pointer", "label", "arrow")
    ]
    groups = [e for e in scene.elements if e.kind == "group"]

    # Pointers, labels and arrows hang below whatever they point at, so
    # the band holding that thing needs clear space under it. Reserved
    # per band rather than once for the scene: an annotation on the array
    # must not push the stack down, and an annotation on the stack must
    # not leave a hole under the array.
    targeted = {e.target_id for e in attached if e.target_id}
    # An arrow sits one row lower than a label or pointer, so it needs
    # the most room; reserve for the deepest kind actually present.
    depth = 2 if any(e.kind == "arrow" for e in attached) else 1
    reserve = config.attachment_gap + depth * config.attached_height

    bands = [(kind, by_kind[kind]) for kind in _BAND_ORDER if by_kind[kind]]
    band_reserve = {
        kind: reserve if any(e.id in targeted for e in elements) else 0
        for kind, elements in bands
    }

    content_height = (
        sum(_band_height(kind, elements, config) for kind, elements in bands)
        + sum(band_reserve.values())
        + config.band_gap * max(0, len(bands) - 1)
    )

    stage_height = config.stage_bottom() - config.stage_top()
    cursor = _Cursor(
        y=config.stage_top() + max(0, (stage_height - content_height) // 2)
    )

    placed: dict[str, PlacedElement] = {}

    def remember(element: LessonElement, box: Box, target: Box | None = None):
        placed[element.id] = PlacedElement(
            id=element.id, kind=element.kind, value=element.value,
            state=element.state, box=box, target_box=target,
        )

    for index, (kind, elements) in enumerate(bands):
        if index:
            cursor.y += config.band_gap

        if kind == "array":
            boxes = layout_array(elements, config, cursor.y)
        elif kind == "node":
            boxes = layout_nodes(len(elements), config, cursor.y)
        elif kind == "stack":
            boxes = layout_stack(len(elements), config, cursor.y)
        elif kind == "code":
            boxes = []
            top = cursor.y
            for element in elements:
                box = layout_code(element.value, config, top)
                boxes.append(box)
                top = box.bottom + config.band_gap
        else:  # text
            boxes = []
            top = cursor.y
            for _ in elements:
                box = layout_text(config, top)
                boxes.append(box)
                top = box.bottom + config.text_row_gap

        for element, box in zip(elements, boxes):
            remember(element, box)

        cursor.y += _band_height(kind, elements, config) + band_reserve[kind]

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
    for element in attached:
        target = placed.get(element.target_id) if element.target_id else None

        if target is None:
            box = _fallback_row(config, cursor)
            remember(element, box)
        elif element.kind == "label":
            remember(element, layout_label(target.box, config), target.box)
        elif element.kind == "pointer":
            remember(element, layout_pointer(target.box, config), target.box)
        else:  # arrow
            remember(element, layout_arrow(target.box, config), target.box)

    # Groups last: their bounds are whatever their children turned out to
    # occupy, which is only known once everything else is placed.
    for group in groups:
        children = [
            placed[element.id]
            for element in scene.elements
            if element.parent_id == group.id and element.id in placed
        ]
        box = (
            layout_group([child.box for child in children], config)
            if children
            else layout_empty_group(config, cursor.y)
        )
        remember(group, box)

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
    )


def layout_lesson(
    lesson: VisualLesson, config: VideoRenderConfig
) -> tuple[SceneLayout, ...]:
    """Lay out every scene, in order."""
    return tuple(layout_scene(scene, config) for scene in lesson.scenes)
