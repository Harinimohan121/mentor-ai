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

from dataclasses import dataclass, field

from app.models.learning import LessonElement, LessonScene, VisualLesson

# Element kinds this renderer can draw. The others are in the contract
# because a lesson may legitimately describe them; they are simply not
# implemented yet, and a lesson using one fails loudly rather than being
# drawn as something it is not.
SUPPORTED_KINDS: frozenset[str] = frozenset(
    {"array", "text", "pointer", "label", "arrow"}
)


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

    # --- type sizes ------------------------------------------------------
    title_size: int = 24
    caption_size: int = 30
    caption_key_size: int = 34
    cell_size: int = 30
    text_size: int = 26
    attached_size: int = 20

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
    lesson: VisualLesson, config: VideoRenderConfig
) -> tuple[SceneTiming, ...]:
    """The whole lesson as durations, in scene order.

    The first scene has no fade in: there is nothing to fade from, and
    opening on a blank canvas would waste the viewer's first half second.
    """
    return tuple(
        SceneTiming(
            scene_id=scene.scene_id,
            hold_seconds=scene_duration(scene, config),
            fade_in_seconds=0.0 if index == 0 else config.fade_seconds,
        )
        for index, scene in enumerate(lesson.scenes)
    )


def total_duration(
    lesson: VisualLesson, config: VideoRenderConfig
) -> float:
    """Wall-clock length of the finished video."""
    return sum(
        timing.hold_seconds + timing.fade_in_seconds
        for timing in build_timeline(lesson, config)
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


def layout_arrow(source: Box, target: Box) -> Box:
    """The rectangle an arrow spans, from its own row to its target."""
    left, right = min(source.center_x, target.center_x), max(
        source.center_x, target.center_x
    )
    top, bottom = min(source.y, target.bottom), max(source.y, target.bottom)
    return Box(x=left, y=top, width=max(1, right - left), height=max(1, bottom - top))


def _fallback_row(config: VideoRenderConfig, cursor: _Cursor) -> Box:
    """Somewhere to put an attached element with nothing to attach to.

    A pointer or a label may have no target_id — the contract allows it,
    since target_id is optional — so it is laid out as a standalone row
    rather than dropped. Not a defect, just an element that names nothing.
    """
    box = layout_text(config, cursor.y)
    cursor.y = box.bottom + config.text_row_gap
    return box


def layout_scene(
    scene: LessonScene, config: VideoRenderConfig
) -> SceneLayout:
    """Place every element in one scene.

    Two passes, because an attached element cannot be positioned before
    the thing it attaches to exists:

      1. arrays and text, which stand on their own
      2. pointers, labels and arrows, placed against their target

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

    arrays = [e for e in scene.elements if e.kind == "array"]
    standalone_text = [e for e in scene.elements if e.kind == "text"]
    attached = [
        e for e in scene.elements if e.kind in ("pointer", "label", "arrow")
    ]

    placed: dict[str, PlacedElement] = {}

    # The array row sits in the upper part of the stage, leaving room
    # beneath it for whatever points at it.
    stage_height = config.stage_bottom() - config.stage_top()
    array_top = config.stage_top() + stage_height // 4

    for element, box in zip(arrays, layout_array(arrays, config, array_top)):
        placed[element.id] = PlacedElement(
            id=element.id, kind=element.kind, value=element.value,
            state=element.state, box=box,
        )

    # Text stacks below the array row, or from the top of the stage when
    # there is no array.
    cursor = _Cursor(
        y=(
            array_top + config.cell_height + config.attached_height
            + 2 * config.attachment_gap
            if arrays
            else config.stage_top() + stage_height // 4
        )
    )
    for element in standalone_text:
        box = layout_text(config, cursor.y)
        cursor.y = box.bottom + config.text_row_gap
        placed[element.id] = PlacedElement(
            id=element.id, kind=element.kind, value=element.value,
            state=element.state, box=box,
        )

    for element in attached:
        target = placed.get(element.target_id) if element.target_id else None

        if target is None:
            box = _fallback_row(config, cursor)
            target_box = None
        elif element.kind == "label":
            box = layout_label(target.box, config)
            target_box = target.box
        elif element.kind == "pointer":
            box = layout_pointer(target.box, config)
            target_box = target.box
        else:  # arrow
            source = layout_text(config, cursor.y)
            cursor.y = source.bottom + config.text_row_gap
            box = layout_arrow(source, target.box)
            target_box = target.box

        placed[element.id] = PlacedElement(
            id=element.id, kind=element.kind, value=element.value,
            state=element.state, box=box, target_box=target_box,
        )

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
