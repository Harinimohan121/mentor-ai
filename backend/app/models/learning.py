"""Shared data contracts passed between agents.

Each agent takes one of these in and/or hands one of these off to the next
agent or to the orchestrator. Keeping them here (rather than defined inside
each agent module) means an agent can depend on another agent's output type
without importing that agent's prompt/call logic.
"""

import math
from typing import Literal, get_args

from pydantic import BaseModel, Field, computed_field

from app.models.identity import concept_id_for
from app.models.learner import (
    ConceptLearningContext,
    LearnerContext,
    LearnerProfile,
)
from app.models.video import LessonVideo


class ConceptAnalysis(BaseModel):
    """Output of the Concept Analysis Agent: what the learner needs to understand."""

    concept: str = Field(description="The core concept name, title-cased")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def concept_id(self) -> str:
        """Stable internal identity, derived from the display name.

        Computed rather than stored on purpose. Gemini is never asked
        for it, so it cannot invent an arbitrary one; it cannot drift
        out of step with `concept`; and because Pydantic ignores it on
        input, a client cannot send an id that disagrees with the name
        it accompanies. The learner model keys history by this.
        """
        return concept_id_for(self.concept)

    def for_prompt(self) -> str:
        """Serialization for a Gemini prompt: teaching content only.

        concept_id is an internal learner-state key. No agent reasons
        about it, so sending it is noise at best and an invitation to
        echo an internal identifier back at the learner at worst.
        Every agent that puts a concept in a prompt uses this, so the
        boundary lives in one place rather than in five prompt strings.
        """
        return self.model_dump_json(indent=2, exclude={"concept_id"})

    difficulty: str = Field(
        description="One of: beginner, intermediate, advanced"
    )
    prerequisites: list[str] = Field(
        description="Concepts the learner should already know before this one"
    )
    subtopics: list[str] = Field(
        description="Key sub-ideas that make up this concept"
    )
    learning_objective: str = Field(
        description=(
            "One sentence describing what the learner should be able to do "
            "after mastering this concept"
        )
    )


class ConceptExplanation(BaseModel):
    """Output of the Concept Explanation Agent: what the concept MEANS.

    A fourth question, kept separate from the three the other teaching
    agents already answer:

      ConceptAnalysis      what concept does this learner need?
      ConceptExplanation   what does that concept actually mean?
      LearningPlan         how should this learner be taught it?
      VisualExplanation    what does it look like as a diagram?

    Structured rather than one prose blob, for two reasons. The frontend
    can lay out named sections instead of rendering a wall of text; and a
    thin answer shows up as a thin field rather than disappearing into the
    middle of a paragraph.
    """

    title: str = Field(
        description="A short heading for the explanation — usually the concept name"
    )
    overview: str = Field(
        description=(
            "Two to four sentences saying what this concept is, in plain "
            "language a beginner can follow without the jargon being "
            "explained first"
        )
    )
    why_it_matters: str = Field(
        description=(
            "The problem this concept solves, and what would be harder, "
            "slower or impossible without it"
        )
    )
    key_idea: str = Field(
        description=(
            "The single central insight — the one thing that, once it "
            "clicks, makes the rest follow"
        )
    )
    how_it_works: list[str] = Field(
        description=(
            "Ordered points walking through how the concept actually "
            "operates, each a complete sentence or two. Include the "
            "conditions the concept depends on at the point they matter."
        )
    )
    example: str = Field(
        description=(
            "One small concrete worked example using real values, not "
            "placeholders, short enough to follow in a few lines"
        )
    )
    important_points: list[str] = Field(
        description=(
            "Consequences, costs, caveats or common traps worth knowing — "
            "including why the concept behaves the way it does"
        )
    )


class ConceptExplanationInvalid(ValueError):
    """A ConceptExplanation violated its contract and must not be shown."""


# Floors against degenerate output, not quality standards. A prose field
# under this length is a placeholder rather than an explanation, and a
# single-entry how_it_works is a paragraph wearing a list's clothes —
# which is exactly what this contract exists to prevent. Clearing them
# says nothing about whether what came back is any good.
_MIN_PROSE_CHARS = 40
_MIN_HOW_IT_WORKS = 3
_MIN_IMPORTANT_POINTS = 2


def _require_prose(value: str, field: str) -> None:
    if not value.strip():
        raise ConceptExplanationInvalid(f"{field} must not be empty")
    if len(value.strip()) < _MIN_PROSE_CHARS:
        raise ConceptExplanationInvalid(
            f"{field} is {len(value.strip())} characters, which is too "
            f"short to explain anything; at least {_MIN_PROSE_CHARS} "
            "expected"
        )


def _require_points(values: list[str], field: str, minimum: int) -> None:
    if len(values) < minimum:
        raise ConceptExplanationInvalid(
            f"{field} has {len(values)} entries; at least {minimum} expected"
        )
    for index, entry in enumerate(values):
        if not entry.strip():
            raise ConceptExplanationInvalid(
                f"{field}[{index}] is blank; omit it instead"
            )


def validate_concept_explanation(
    explanation: ConceptExplanation,
) -> ConceptExplanation:
    """Check an explanation is substantive enough to put in front of a learner.

    Structural only. It cannot tell whether the explanation is correct or
    well pitched — no automated check can — but it can tell that every
    section was actually written, and that `how_it_works` really is a
    walkthrough rather than one sentence in a list.

    Raises rather than repairing: a degenerate explanation means the agent
    misbehaved, and padding it here would hide that behind text Mentor
    invented rather than taught.

    Returns the same object, so callers can wrap the call site.
    """
    # title is a heading, not prose — "Binary Search" is a perfectly good
    # one, so it only has to exist.
    if not explanation.title.strip():
        raise ConceptExplanationInvalid("title must not be empty")

    _require_prose(explanation.overview, "overview")
    _require_prose(explanation.why_it_matters, "why_it_matters")
    _require_prose(explanation.key_idea, "key_idea")
    _require_prose(explanation.example, "example")

    _require_points(explanation.how_it_works, "how_it_works", _MIN_HOW_IT_WORKS)
    _require_points(
        explanation.important_points,
        "important_points",
        _MIN_IMPORTANT_POINTS,
    )
    return explanation


class LearningPlan(BaseModel):
    """Output of the Learning Planner Agent: how Mentor should teach it."""

    steps: list[str] = Field(
        description="Ordered teaching steps, from foundational to full understanding"
    )
    explanation_style: str = Field(
        description=(
            "How this concept should best be taught, e.g. visual, verbal, "
            "example-driven, analogy-based"
        )
    )
    estimated_steps: int = Field(description="Number of steps in the plan")


class VisualElement(BaseModel):
    """One data element as it appears at a given step of a visualization."""

    value: str = Field(description="What to display, e.g. '40'")
    state: Literal["default", "highlighted", "eliminated", "found"] = Field(
        description=(
            "default = not yet relevant, highlighted = currently being "
            "examined, eliminated = ruled out of the search space, "
            "found = the answer"
        )
    )


class VisualStep(BaseModel):
    """One frame of a visual explanation: the full element state + narration."""

    step: int
    elements: list[VisualElement] = Field(
        description="The complete visual at this step, in display order"
    )
    explanation: str = Field(
        description="One sentence narrating what happens at this step"
    )


class VisualExplanation(BaseModel):
    """Output of the Visual Explanation Agent: how to visualize the concept.

    This is NOT an image and NOT a video. It's a structured, step-by-step
    description of what the diagram shows at each moment, which the
    frontend plays back as an animation: element states change between
    frames and the narration changes with them. Every frame carries the
    complete visual, so playing the sequence needs no interpretation of
    the concept — only of the states.
    """

    visual_type: Literal["array"] = Field(
        description="Which kind of diagram the frontend should render"
    )
    title: str
    description: str = Field(description="One sentence describing the visualization overall")
    steps: list[VisualStep]


# --------------------------------------------------------------------------
# the visual lesson
#
# The richer, concept-independent description of the same teaching. This
# is what the Visual Explanation Agent now produces; VisualExplanation
# above is derived from it by VisualLesson.for_frames().
#
# Why both exist: the models above are a picture of one array, which is
# all the current frontend can draw and all the current prompts need.
# This section describes a lesson semantically — what things are, not
# what they look like — which is what a renderer will eventually need to
# turn into video. Keeping the small one as a projection of the big one
# means there is one source of truth rather than two that drift.
# --------------------------------------------------------------------------

ElementKind = Literal[
    "array",
    "text",
    "pointer",
    "label",
    "group",
    "arrow",
    "code",
    "stack",
    "node",
]

# The lesson vocabulary, deliberately concept-independent.
#
# Not to be confused with VisualElement.state above, which is the older,
# narrower set the frontend understands and which keeps the
# search-flavoured 'eliminated' and 'found'. Those two describe what
# happens in a search, not what happens in a visualization, so they have
# no place in a vocabulary that also has to serve recursion, sorting,
# stacks, trees and code execution. Mapping between the two is the
# projection's job and happens in exactly one place.
VisualState = Literal[
    "default",
    "highlighted",
    "active",
    "muted",
]


class LessonElement(BaseModel):
    """One thing on screen, described by what it IS rather than where it is.

    Deliberately carries no geometry. A renderer decides position, size,
    colour and font from `kind`; an agent asked for coordinates would
    invent different ones every run and could not be held to a layout it
    cannot see.
    """

    id: str = Field(
        description=(
            "Stable semantic identity, e.g. 'array_3' or 'mid_pointer'. "
            "The SAME logical object keeps the SAME id in every scene it "
            "appears in — that is how a renderer knows to move a thing "
            "rather than replace it. Two different things never share an id."
        )
    )
    kind: ElementKind = Field(
        description="What sort of thing this is, semantically"
    )
    value: str = Field(
        description="What it holds or says, e.g. '42', 'low', 'return n * f(n-1)'"
    )
    state: VisualState = Field(
        default="default",
        description=(
            "default = present but not the focus, highlighted = what the "
            "learner should look at now, active = taking part in what is "
            "happening now, muted = deliberately out of play"
        ),
    )
    parent_id: str | None = Field(
        default=None,
        description=(
            "The id of the element that contains this one — how a group, "
            "stack or node gets its structure. Null for a top-level element."
        ),
    )
    target_id: str | None = Field(
        default=None,
        description=(
            "The id of the element this one points AT, for a pointer or an "
            "arrow. Null for everything else."
        ),
    )


class LessonScene(BaseModel):
    """One semantic teaching state: the whole picture, plus what to say.

    A scene is a state of the explanation, NOT a slot on a video
    timeline. It carries no duration: how long it should be on screen
    follows from how long its narration takes to say, which is a
    renderer's question and not something a language model can answer.
    """

    scene_id: str = Field(
        description="Stable identity for this scene, e.g. 'compare_middle'"
    )
    purpose: Literal["setup", "step", "contrast", "result", "recap"] = Field(
        description=(
            "What this scene is for: setup = establish the starting "
            "picture, step = advance the procedure, contrast = show a case "
            "that fails beside one that works, result = the outcome, "
            "recap = draw the idea together"
        )
    )
    elements: list[LessonElement] = Field(
        description=(
            "The COMPLETE picture at this moment, in display order — not "
            "the difference from the previous scene. A scene has to stand "
            "on its own so nothing has to replay the lesson to draw it."
        )
    )
    caption: str = Field(
        description=(
            "Short text shown on screen, a phrase or one brief sentence. "
            "This is read at a glance while looking at the diagram."
        )
    )
    narration: str = Field(
        description=(
            "The full spoken teaching sentence or two for this scene. "
            "Written to be heard, not skimmed, so it can be longer and "
            "more explanatory than the caption. Never a copy of it."
        )
    )
    emphasis: Literal["normal", "key"] = Field(
        default="normal",
        description=(
            "'key' marks a scene the whole explanation turns on, so a "
            "renderer can give it more room. Use it sparingly."
        ),
    )


class VisualLesson(BaseModel):
    """A complete visual explanation described semantically, scene by scene.

    Output of the Visual Explanation Agent. Carries no timing, no
    geometry and no media settings: everything here is about what is
    being taught and what is on screen, and everything about how that
    becomes pixels or seconds belongs to a renderer that does not exist
    yet.
    """

    title: str = Field(description="What this visual lesson is called")
    introduction: str = Field(
        description=(
            "One or two sentences orienting the learner before the first "
            "scene: what they are about to watch and what to look for."
        )
    )
    scenes: list[LessonScene] = Field(
        description="The teaching states, in the order the learner meets them"
    )

    def for_frames(self) -> VisualExplanation:
        """Project down to the older contract the frontend renders today.

        Deterministic and pure: it builds new objects, reads nothing
        outside `self`, mutates nothing, and the same lesson always
        projects to the same frames.

        One scene becomes one frame, numbered from 1 in scene order.

        Which elements are drawn: the scene's `array` elements, in order.
        A frame is a row of boxes and that is what an array is, so
        anything else — a pointer, a label, a code block — has no
        faithful place in it and is left out rather than drawn as
        something it is not.

        The fallback: a scene with NO array elements would otherwise
        project to an empty frame, so instead every element in the scene
        is drawn as a box holding its `value`. That is a plain textual
        stand-in, not a real rendering — a long `text` element will look
        cramped in a box meant for '42'. It exists so a lesson about a
        tree or a stack still produces something structurally valid for
        the current frontend instead of a blank stage. Doing this
        properly is the renderer's job in a later phase.
        """
        steps: list[VisualStep] = []

        for number, scene in enumerate(self.scenes, 1):
            drawable = [
                element for element in scene.elements if element.kind == "array"
            ]
            if not drawable:
                drawable = list(scene.elements)

            steps.append(
                VisualStep(
                    step=number,
                    elements=[
                        VisualElement(
                            value=element.value,
                            state=PROJECTED_STATE[element.state],
                        )
                        for element in drawable
                    ],
                    # Validation requires a caption, so the fallback is
                    # unreachable through the normal path; it is here so
                    # projecting an unvalidated lesson still yields a
                    # frame with something written on it.
                    explanation=scene.caption.strip() or scene.narration,
                )
            )

        return VisualExplanation(
            visual_type="array",
            title=self.title,
            description=self.introduction,
            steps=steps,
        )


# How the lesson vocabulary collapses into the four states the frontend
# knows. Two of those four — 'eliminated' and 'found' — are search-
# specific and are deliberately never produced here: a generic lesson has
# no way to know that muting an element means it was ruled out rather
# than merely set aside, and asserting it would be inventing meaning.
#
#   default     -> default        unchanged
#   highlighted -> highlighted    unchanged
#   active      -> highlighted    the nearest thing the old set can say
#   muted       -> default        'de-emphasised' has no older equivalent,
#                                 and 'eliminated' would overstate it
PROJECTED_STATE: dict[str, str] = {
    "default": "default",
    "highlighted": "highlighted",
    "active": "highlighted",
    "muted": "default",
}


class VisualLessonInvalid(ValueError):
    """A VisualLesson violated its contract and must not be used."""


# Below this, a lesson is a single picture with narration rather than a
# sequence, and there is nothing for a renderer to animate between.
_MIN_SCENES = 2


def validate_visual_lesson(lesson: VisualLesson) -> VisualLesson:
    """Check a lesson is structurally sound before anything builds on it.

    Structural only, and deliberately concept-independent. There is no
    rule here about which state may follow which, because any such rule
    would encode one algorithm's shape: 'nothing is found before
    something is highlighted' is true of a search and meaningless for a
    stack, a recursion trace or a class diagram. What is checked is what
    holds for every subject — that ids identify things, that references
    resolve, and that nothing is blank.

    Raises rather than repairing, like every other validator here. A
    lesson with a dangling parent_id is a lesson the agent got wrong, and
    quietly dropping the reference would hide that behind a diagram that
    silently lost its structure.

    Returns the same object, so callers can wrap the call site.
    """
    if not lesson.title.strip():
        raise VisualLessonInvalid("title must not be empty")
    if not lesson.introduction.strip():
        raise VisualLessonInvalid("introduction must not be empty")
    if len(lesson.scenes) < _MIN_SCENES:
        raise VisualLessonInvalid(
            f"lesson has {len(lesson.scenes)} scenes; at least "
            f"{_MIN_SCENES} are needed for there to be a sequence"
        )

    seen_scene_ids: set[str] = set()

    # An id names one thing for the whole lesson, so the same id
    # reappearing in a later scene is the SAME element — that recurrence
    # is the entire point, and it is what lets a renderer move a box
    # instead of destroying and recreating it. What must not happen is
    # one id standing for two different things, which is caught by
    # holding each id to the kind it was first used with.
    kind_of_id: dict[str, str] = {}
    first_seen_in: dict[str, str] = {}

    for position, scene in enumerate(lesson.scenes, 1):
        where = f"scene {position}"

        if not scene.scene_id.strip():
            raise VisualLessonInvalid(f"{where} has a blank scene_id")
        if scene.scene_id in seen_scene_ids:
            raise VisualLessonInvalid(
                f"{where} repeats scene_id {scene.scene_id!r}; a scene id "
                "must name one scene"
            )
        seen_scene_ids.add(scene.scene_id)

        if not scene.caption.strip():
            raise VisualLessonInvalid(f"{where} has a blank caption")
        if not scene.narration.strip():
            raise VisualLessonInvalid(f"{where} has a blank narration")
        if not scene.elements:
            raise VisualLessonInvalid(
                f"{where} has no elements; there would be nothing to show"
            )

        ids_here: set[str] = set()
        for index, element in enumerate(scene.elements):
            at = f"{where} element {index}"

            if not element.id.strip():
                raise VisualLessonInvalid(f"{at} has a blank id")
            if element.id in ids_here:
                raise VisualLessonInvalid(
                    f"{at} repeats id {element.id!r} within the same scene; "
                    "a reference to it could not be resolved"
                )
            ids_here.add(element.id)

            if not element.value.strip():
                raise VisualLessonInvalid(
                    f"{at} ({element.id!r}) has a blank value"
                )

            known_kind = kind_of_id.get(element.id)
            if known_kind is not None and known_kind != element.kind:
                raise VisualLessonInvalid(
                    f"{at} uses id {element.id!r} for a {element.kind!r}, "
                    f"but {first_seen_in[element.id]} used it for a "
                    f"{known_kind!r}; one id must name one thing"
                )
            kind_of_id[element.id] = element.kind
            first_seen_in.setdefault(element.id, where)

        # Resolved after the whole scene is read, so an element may refer
        # to one declared after it.
        for index, element in enumerate(scene.elements):
            at = f"{where} element {index} ({element.id!r})"

            if element.parent_id is not None:
                if element.parent_id == element.id:
                    raise VisualLessonInvalid(f"{at} is its own parent")
                if element.parent_id not in ids_here:
                    raise VisualLessonInvalid(
                        f"{at} has parent_id {element.parent_id!r}, which is "
                        f"not in {where}"
                    )

            if element.target_id is not None and element.target_id not in ids_here:
                raise VisualLessonInvalid(
                    f"{at} has target_id {element.target_id!r}, which is not "
                    f"in {where}"
                )

    return lesson


# --------------------------------------------------------------------------
# assessment
# --------------------------------------------------------------------------

QuestionType = Literal[
    "conceptual", "application", "reasoning", "prediction", "recall"
]

OptionId = Literal["A", "B", "C", "D"]


class AnswerOption(BaseModel):
    """One choice in a multiple-choice question."""

    id: OptionId = Field(
        description="Stable identifier for this option: A, B, C or D"
    )
    text: str = Field(description="The option exactly as the learner reads it")


class QuestionForLearner(BaseModel):
    """One question as the browser is allowed to see it.

    Defined before AssessmentQuestion because that is the model which
    produces one. Everything capable of giving the answer away is absent
    by construction rather than by remembering to strip it: there is no
    correct_option_id field here to leak, and no misconception_target to
    tell the learner what Mentor suspects they get wrong.
    """

    number: int = Field(
        ge=1,
        description=(
            "Position in the assessment, from 1. Assigned by the server, "
            "and how a submitted answer says which question it answers."
        ),
    )
    question: str
    type: QuestionType
    difficulty: Literal["beginner", "intermediate", "advanced"]
    options: list[AnswerOption]


class LearnerAssessment(BaseModel):
    """The whole question set as the browser sees it: no answer key.

    `assessment_id` is what replaces sending the key. The full assessment
    stays server-side, and this opaque handle is how a submission says
    which one it is answering.
    """

    assessment_id: str = Field(
        description=(
            "Opaque handle for the stored assessment. Send it back with "
            "the learner's answers; it carries no meaning on its own."
        )
    )
    questions: list[QuestionForLearner]


class AssessmentQuestion(BaseModel):
    """One multiple-choice question, INTERNAL — this one carries the key.

    Three of its fields must never reach the browser before the learner
    has submitted: `correct_option_id` and `answer_explanation` give the
    answer away outright, and `misconception_target` tells the learner
    what Mentor suspects. `for_learner()` builds the safe view; the full
    object lives only in the assessment store.
    """

    question: str = Field(
        description="The question, as one clear sentence the learner reads"
    )
    options: list[AnswerOption] = Field(
        description=(
            "The choices offered, normally four. Exactly one is correct, "
            "and the wrong ones should be plausible to someone who half "
            "understands the idea — not obvious filler."
        )
    )
    correct_option_id: OptionId = Field(
        description="INTERNAL — the id of the one correct option"
    )
    answer_explanation: str = Field(
        description=(
            "INTERNAL until the learner submits — one or two sentences "
            "saying why the correct option is correct, shown afterwards in "
            "the review"
        )
    )
    type: QuestionType = Field(
        description=(
            "conceptual = why it works, application = applying it to a new "
            "case, reasoning = working an argument through, prediction = "
            "saying what a given input produces, recall = remembering a "
            "definition or fact"
        )
    )
    difficulty: Literal["beginner", "intermediate", "advanced"]
    misconception_target: str | None = Field(
        default=None,
        description=(
            "INTERNAL — never display this to the learner. When this "
            "question exists to check whether a previously observed "
            "misconception has been resolved, this is that misconception's "
            "text copied exactly, so the learner model can tell which "
            "misunderstanding the answer is evidence about. Null for an "
            "ordinary question."
        ),
    )

    def for_learner(self, number: int) -> QuestionForLearner:
        """The same question with everything that gives the answer away removed."""
        return QuestionForLearner(
            number=number,
            question=self.question,
            type=self.type,
            difficulty=self.difficulty,
            options=self.options,
        )


class Assessment(BaseModel):
    """Stage 1 output of the Assessment Agent: the generated question set.

    INTERNAL. It holds the answer key, so it never leaves the server —
    the browser receives the LearnerAssessment built from it.
    """

    questions: list[AssessmentQuestion]

    def for_learner(self, assessment_id: str) -> LearnerAssessment:
        """Build the browser-safe view, numbering the questions from 1."""
        return LearnerAssessment(
            assessment_id=assessment_id,
            questions=[
                question.for_learner(number)
                for number, question in enumerate(self.questions, 1)
            ],
        )


class AssessmentInvalid(ValueError):
    """A generated assessment is unusable and must not be put to a learner."""


# One sitting asks at most this many questions. A product rule about how
# much to ask of a learner at once, not a limit the model is trusted to
# respect.
MAX_QUESTIONS = 5

# Below this, there is not enough evidence to read anything into the
# score: one question out of one is 0.0 or 1.0 and nothing between.
MIN_QUESTIONS = 2

_MIN_OPTIONS = 2
_MAX_OPTIONS = 4


def validate_assessment(assessment: Assessment) -> Assessment:
    """Cap the question set at MAX_QUESTIONS, then check every question works.

    The cap is the one place this module repairs rather than raises, and
    the distinction is deliberate. Question count is a presentation rule:
    taking the first five of six falsifies nothing, and failing a whole
    lesson — five Gemini calls already spent — because the agent wrote one
    question too many would serve nobody.

    Everything else raises. A question whose correct_option_id names no
    option cannot be marked, and grading against a broken key would feed
    invented evidence into mastery, which is exactly what the rest of this
    module refuses to do.

    Returns the assessment, trimmed if it was over-long.
    """
    questions = assessment.questions
    if len(questions) > MAX_QUESTIONS:
        questions = questions[:MAX_QUESTIONS]
        assessment = Assessment(questions=questions)

    if len(questions) < MIN_QUESTIONS:
        raise AssessmentInvalid(
            f"assessment has {len(questions)} questions; at least "
            f"{MIN_QUESTIONS} are needed to read anything into the score"
        )

    for position, question in enumerate(questions, 1):
        where = f"question {position}"

        if not question.question.strip():
            raise AssessmentInvalid(f"{where} has no text")
        if not question.answer_explanation.strip():
            raise AssessmentInvalid(f"{where} has no answer_explanation")

        if not _MIN_OPTIONS <= len(question.options) <= _MAX_OPTIONS:
            raise AssessmentInvalid(
                f"{where} offers {len(question.options)} options; between "
                f"{_MIN_OPTIONS} and {_MAX_OPTIONS} expected"
            )

        ids = [option.id for option in question.options]
        if len(set(ids)) != len(ids):
            raise AssessmentInvalid(
                f"{where} repeats an option id: {ids} — an answer could not "
                "be matched to one option"
            )
        for option in question.options:
            if not option.text.strip():
                raise AssessmentInvalid(
                    f"{where} option {option.id} has no text"
                )

        if question.correct_option_id not in ids:
            raise AssessmentInvalid(
                f"{where} marks {question.correct_option_id!r} correct, but "
                f"only offers {ids} — it cannot be marked"
            )

        if (
            question.misconception_target is not None
            and not question.misconception_target.strip()
        ):
            raise AssessmentInvalid(
                f"{where} has a blank misconception_target; use null instead"
            )

    return assessment


class SubmittedAnswer(BaseModel):
    """One question's answer as the learner left it."""

    number: int = Field(ge=1, description="Which question this answers")
    selected_option_id: OptionId | None = Field(
        default=None,
        description="The option chosen, or null if left unanswered",
    )


class AssessmentSubmission(BaseModel):
    """Every answer from one sitting, submitted together.

    One submission is one learning attempt. The learner model is updated
    from it exactly once, however many questions it contains — five
    answers are five pieces of evidence about a single attempt, not five
    attempts.
    """

    assessment_id: str = Field(
        description="The handle /learn returned with the questions"
    )
    answers: list[SubmittedAnswer] = Field(
        default_factory=list,
        description=(
            "One entry per answered question. Questions left out are "
            "treated as unanswered, so an empty list is a valid — if "
            "unhelpful — submission."
        ),
    )


class AssessmentSubmissionInvalid(ValueError):
    """A submission does not fit the assessment it claims to answer."""


class QuestionOutcome(BaseModel):
    """How one question went. Produced only AFTER the learner submits.

    This is where the answer key legitimately becomes visible: the learner
    has committed to their choices, so showing what was right is teaching
    rather than cheating. misconception_target stays absent even here —
    it is internal bookkeeping, and no learner needs to read it.
    """

    number: int
    question: str
    options: list[AnswerOption]
    selected_option_id: OptionId | None = Field(
        description="What the learner chose, or null if they skipped it"
    )
    correct_option_id: OptionId
    is_correct: bool
    answer_explanation: str


class AssessmentReview(BaseModel):
    """The marked assessment: what was right, what was not, and the tally.

    Deterministic throughout. Nothing here is a model's opinion — it is
    the learner's selections checked against the key.
    """

    correct_count: int = Field(ge=0)
    total_questions: int = Field(ge=1)
    outcomes: list[QuestionOutcome]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def score(self) -> float:
        """Proportion answered correctly, 0.0-1.0.

        Computed, not stored and not asked of a model: it is arithmetic
        over facts, and a language model given the chance to do it is a
        language model given the chance to get it wrong.
        """
        return round(self.correct_count / self.total_questions, 4)

    def incorrect(self) -> list[QuestionOutcome]:
        """The questions that went wrong — what a re-explanation is for."""
        return [outcome for outcome in self.outcomes if not outcome.is_correct]

    def checked_misconceptions(
        self, assessment: "Assessment"
    ) -> list[str]:
        """Misconception targets of the questions the learner actually answered.

        A skipped question checked nothing. Treating it as a check would
        let a learner resolve a misconception by ignoring the question
        about it, which inverts the entire point of targeted checking.

        Takes the assessment because targets live there and deliberately
        never reach the review — the review is shown to the learner.
        """
        answered = {
            outcome.number
            for outcome in self.outcomes
            if outcome.selected_option_id is not None
        }
        targets: list[str] = []
        for number, question in enumerate(assessment.questions, 1):
            if number not in answered:
                continue
            target = question.misconception_target
            if target and target not in targets:
                targets.append(target)
        return targets


def grade_submission(
    assessment: Assessment, submission: AssessmentSubmission
) -> AssessmentReview:
    """Mark the learner's selections against the answer key.

    Unanswered questions count as incorrect rather than being dropped from
    the denominator. Skipping a question is not neutral: the alternative
    would let a learner score 1.0 by answering only the one they were sure
    of.

    Raises on a submission that does not fit the assessment — a duplicate
    or out-of-range question number means the client is out of step with
    what the server stored, and grading it anyway would mark answers
    against the wrong questions.
    """
    total = len(assessment.questions)

    selected: dict[int, str | None] = {}
    for answer in submission.answers:
        if answer.number in selected:
            raise AssessmentSubmissionInvalid(
                f"question {answer.number} was answered twice"
            )
        if not 1 <= answer.number <= total:
            raise AssessmentSubmissionInvalid(
                f"submission answers question {answer.number}, but this "
                f"assessment has {total} questions"
            )
        selected[answer.number] = answer.selected_option_id

    outcomes: list[QuestionOutcome] = []
    for number, question in enumerate(assessment.questions, 1):
        choice = selected.get(number)
        outcomes.append(
            QuestionOutcome(
                number=number,
                question=question.question,
                options=question.options,
                selected_option_id=choice,
                correct_option_id=question.correct_option_id,
                is_correct=choice == question.correct_option_id,
                answer_explanation=question.answer_explanation,
            )
        )

    return AssessmentReview(
        correct_count=sum(1 for outcome in outcomes if outcome.is_correct),
        total_questions=total,
        outcomes=outcomes,
    )


class AssessmentJudgement(BaseModel):
    """What the grader is asked for — everything about the attempt EXCEPT score.

    Score is arithmetic and is computed from the marked review, so asking
    for it here would invite a second, disagreeing number. What is left is
    the part that genuinely needs reading: how the pattern of right and
    wrong should be read, what it reveals, and what to say about it.
    """

    understanding: Literal["mastered", "partial", "struggling"] = Field(
        description=(
            "Qualitative reading of this attempt as a whole. Deliberately "
            "not computed from the proportion correct: the project has no "
            "validated score boundaries, so the grader judges this from "
            "which questions went wrong, not just how many."
        )
    )
    misconceptions: list[str] = Field(
        description=(
            "Specific misunderstandings THIS attempt reveals, inferred "
            "from the wrong options actually chosen; empty list if the "
            "attempt reveals none."
        )
    )
    feedback: str = Field(
        description=(
            "Two or three sentences addressed to the learner about this "
            "attempt. Not a decision about what to teach next."
        )
    )


class AssessmentResult(BaseModel):
    """Stage 2 output of the Assessment Agent: judgement of ONE attempt.

    Everything here describes the assessment just submitted, and nothing
    else. It is not a view of the learner's accumulated state: that is
    ConceptProgress, which the learner model derives from results like
    this one.

    The four fields answer four different questions, and are not
    interchangeable:

      score          the proportion of questions answered correctly
      understanding  the grader's qualitative reading of the same attempt
      misconceptions what the wrong answers actually revealed
      feedback       what to tell the learner about this attempt

    score now comes from marking and understanding from the grader, which
    is why no rule ties them together: they are two different kinds of
    evidence about the same sitting, and forcing agreement would throw one
    of them away. The Adaptation Agent branches on `understanding`, so it
    is a closed set rather than free text.
    """

    score: float = Field(
        description=(
            "Proportion of the assessment answered correctly, from 0.0 to "
            "1.0. Computed from the marked review, never from a model."
        )
    )
    understanding: Literal["mastered", "partial", "struggling"] = Field(
        description=(
            "Qualitative reading of the same attempt. Deliberately not "
            "computed from score: the project has no validated score "
            "boundaries, so the grader judges this directly."
        )
    )
    misconceptions: list[str] = Field(
        description=(
            "Specific misunderstandings THIS attempt reveals; empty list "
            "if the answers are sound. Never a restatement of "
            "misconceptions already on record — those live in the learner "
            "model, and only it decides whether they stay open or are "
            "cleared."
        )
    )
    feedback: str = Field(
        description=(
            "A few sentences addressed to the learner about this attempt. "
            "Not a decision about what to teach next."
        )
    )


class AssessmentResultInvalid(ValueError):
    """An AssessmentResult violated its contract and must not be used."""


def validate_assessment_result(result: AssessmentResult) -> AssessmentResult:
    """Check a graded result is structurally safe before anything acts on it.

    Structural invariants only. Notably absent: any rule tying `score` to
    `understanding`. The project has established no validated mapping
    between them, so rejecting 0.9-with-struggling would mean enforcing
    an educational claim it cannot support. Their coherence is asked for
    in the grading prompt, not imposed here.

    Raises rather than repairing. A malformed grade means the grader
    misbehaved, and quietly substituting a plausible value would feed
    invented evidence into mastery and misconception state.

    Returns the same object, so callers can wrap the call site.
    """
    if not math.isfinite(result.score):
        raise AssessmentResultInvalid(
            f"score must be a finite number, got {result.score!r}"
        )
    if not 0.0 <= result.score <= 1.0:
        raise AssessmentResultInvalid(
            f"score must be between 0.0 and 1.0, got {result.score!r}"
        )

    allowed = get_args(AssessmentResult.model_fields["understanding"].annotation)
    if result.understanding not in allowed:
        raise AssessmentResultInvalid(
            f"understanding must be one of {allowed}, got "
            f"{result.understanding!r}"
        )

    for index, misconception in enumerate(result.misconceptions):
        if not isinstance(misconception, str):
            raise AssessmentResultInvalid(
                f"misconceptions[{index}] must be a string, got "
                f"{type(misconception).__name__}"
            )
        if not misconception.strip():
            # A blank entry is silently dropped by the learner model's
            # deduplication, so accepting one discards part of the
            # grader's output without anyone noticing.
            raise AssessmentResultInvalid(
                f"misconceptions[{index}] is blank; omit it instead"
            )

    if not result.feedback.strip():
        raise AssessmentResultInvalid("feedback must not be empty")

    return result


class AdaptationDecision(BaseModel):
    """Output of the Adaptation Agent: what Mentor should change next.

    Deliberately a decision and nothing more — this agent never produces
    teaching content itself. The orchestrator reads `action` and invokes
    whichever agent actually does the work, which is what keeps the
    Visual Explanation Agent meaningful.
    """

    action: Literal[
        "re_explain", "increase_difficulty", "move_to_next", "reassess"
    ] = Field(
        description=(
            "re_explain = teach this same concept again, differently; "
            "increase_difficulty = same concept, more demanding treatment; "
            "move_to_next = learner is ready for a new concept; "
            "reassess = the evidence was inconclusive, ask again"
        )
    )
    reason: str = Field(
        description=(
            "One sentence justifying the decision, referring to how the "
            "learner actually performed"
        )
    )
    target_misconception: str | None = Field(
        description=(
            "The specific misunderstanding a re-explanation must fix. "
            "Null unless the action calls for re-teaching."
        )
    )
    new_explanation_style: str | None = Field(
        description=(
            "A different teaching style to try next, e.g. example-driven. "
            "Null when the explanation approach should not change."
        )
    )
    difficulty: Literal["beginner", "intermediate", "advanced"] = Field(
        description="The level the next teaching step should target"
    )


class LearningSession(BaseModel):
    """What the orchestrator hands back when a learner asks to learn something.

    Carries both ways of learning the concept — the written explanation
    and the animated one — because which the learner prefers is their
    choice to make once they can see what the concept is, not one Mentor
    should make for them. Both are produced by their own agent; choosing
    between them changes what is displayed, never what was taught.

    Stops at the generated questions: adapting requires answers, and the
    learner has not given any yet. Their submission arrives as a separate
    request and produces an AdaptationOutcome.
    """

    concept: ConceptAnalysis
    explanation: ConceptExplanation = Field(
        description=(
            "The written explanation of what this concept means — what "
            "Text mode shows."
        )
    )
    plan: LearningPlan
    visual_explanation: VisualExplanation = Field(
        description=(
            "The step-by-step animation of the same concept — what Visual "
            "mode plays. Projected from visual_lesson below, never "
            "generated separately."
        )
    )
    visual_lesson: VisualLesson | None = Field(
        default=None,
        description=(
            "The full semantic lesson the frames and the video were both "
            "produced from. Carried so the richer description is "
            "available to anything that needs it. Optional so the "
            "contract stays additive."
        ),
    )
    video: LessonVideo | None = Field(
        default=None,
        description=(
            "The rendered video of visual_lesson, or the reason there "
            "isn't one. Null only if video production was not attempted. "
            "A lesson whose video failed is still a complete lesson — the "
            "explanation, plan and assessment do not depend on it."
        ),
    )
    assessment: LearnerAssessment = Field(
        description=(
            "The questions, with no answer key: the key stays server-side "
            "and is reached through assessment_id."
        )
    )
    learner_context: LearnerContext = Field(
        description=(
            "The general experience used to personalize this lesson. "
            "Returned so it is visible what Mentor knew about the learner; "
            "empty lists mean it knew nothing yet."
        )
    )
    concept_context: ConceptLearningContext | None = Field(
        default=None,
        description=(
            "Prior evidence for this specific concept, when the learner "
            "has attempted it before. Null the first time they meet it."
        ),
    )


class NextLessonState(BaseModel):
    """Whether the teaching that follows an attempt was actually produced.

    This field exists because of a real failure mode. The learner model
    is committed before the next lesson is generated — deliberately, so
    the re-plan reads the attempt that triggered it — which leaves a
    window where the evidence is recorded and the generation that
    follows fails. Returning a 500 there would tell the client the
    submission failed when in fact it succeeded and was written down,
    and a retry would record the attempt twice.

    So the outcome says explicitly which of three things happened. The
    assessment result is valid and committed in all of them.
    """

    status: Literal["generated", "not_required", "unavailable"] = Field(
        description=(
            "generated = a new lesson and video were produced; "
            "not_required = the decision called for no new teaching "
            "(move_to_next, reassess); unavailable = generation was "
            "attempted and failed, and the recorded result still stands"
        )
    )
    reason: str | None = Field(
        default=None,
        description=(
            "A short, learner-safe sentence when status is 'unavailable'. "
            "Never a traceback, a path, or a provider message."
        ),
    )


# What a learner is told when the follow-up lesson could not be built.
# Their result is safe; only the next explanation is missing.
NEXT_LESSON_UNAVAILABLE = (
    "Your answers were marked and saved, but Mentor could not prepare the "
    "next explanation just now. You can try this concept again."
)


class AdaptationTrace(BaseModel):
    """What changed between the lesson just taught and the one that follows.

    Structured metadata rather than analytics: it is the smallest thing
    that makes an adaptation observable, testable and explainable without
    a database. Every field is already known at the moment the decision
    is carried out; nothing here is measured or inferred.
    """

    action: Literal[
        "re_explain", "increase_difficulty", "move_to_next", "reassess"
    ]
    previous_lesson_title: str | None = None
    next_lesson_title: str | None = None
    previous_explanation_style: str | None = None
    next_explanation_style: str | None = None
    targeted_misconception: str | None = Field(
        default=None,
        description=(
            "INTERNAL — the misconception the next lesson was built to "
            "address. Present so adaptation can be inspected and tested; "
            "never rendered to a learner."
        ),
    )
    difficulty: str | None = None
    active_misconceptions_before: list[str] = Field(
        default_factory=list,
        description="INTERNAL — open misconceptions as they stood before this attempt",
    )
    mastery_before: float | None = None
    mastery_after: float | None = None


class AdaptationOutcome(BaseModel):
    """What the orchestrator hands back once the learner has submitted.

    Carries how the learner did, question by question and overall, what
    Mentor decided to do about it, and — when the decision called for new
    teaching — the explanation itself.

    The two actions that ask for more teaching on the same concept are
    carried out: re_explain produces a different explanation, and
    increase_difficulty a more demanding one. move_to_next is returned as
    a decision only, since no next-concept mechanism exists yet, and
    reassess asks for another question set rather than another lesson.
    """

    review: AssessmentReview = Field(
        description=(
            "The marked assessment: which questions were right, what the "
            "learner picked, and what was correct. Safe to show now that "
            "the answers are committed."
        )
    )
    result: AssessmentResult
    decision: AdaptationDecision
    learner: LearnerProfile = Field(
        description="The learner's profile after recording this attempt"
    )
    next_visual_explanation: VisualExplanation | None = Field(
        default=None,
        description=(
            "A newly generated explanation carrying out the decision — "
            "re-teaching for re_explain, a harder treatment for "
            "increase_difficulty. Never the previous explanation reused. "
            "Null for move_to_next and reassess, which call for no new "
            "lesson on this concept."
        ),
    )
    next_visual_lesson: VisualLesson | None = Field(
        default=None,
        description=(
            "The semantic lesson next_visual_explanation was projected "
            "from, carried for the same reason it is on LearningSession. "
            "Null whenever next_visual_explanation is."
        ),
    )
    next_video: LessonVideo | None = Field(
        default=None,
        description=(
            "The video of next_visual_lesson. Null whenever there is no "
            "new lesson to render — move_to_next and reassess produce no "
            "teaching content, so they produce no video either."
        ),
    )
    next_lesson: NextLessonState = Field(
        default_factory=lambda: NextLessonState(status="not_required"),
        description=(
            "Why next_visual_lesson is or is not present. Distinguishes "
            "'the decision called for nothing' from 'it was attempted and "
            "failed', which the null alone cannot."
        ),
    )
    trace: AdaptationTrace | None = Field(
        default=None,
        description=(
            "What changed between this lesson and the next one, and on "
            "what evidence. For inspection and evaluation; the learner "
            "interface does not render it."
        ),
    )
