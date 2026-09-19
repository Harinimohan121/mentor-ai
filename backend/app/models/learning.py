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

    This is NOT an image. It's a structured, step-by-step description that a
    frontend renders as an interactive diagram.
    """

    visual_type: Literal["array"] = Field(
        description="Which kind of diagram the frontend should render"
    )
    title: str
    description: str = Field(description="One sentence describing the visualization overall")
    steps: list[VisualStep]


class AssessmentQuestion(BaseModel):
    """One question posed to the learner."""

    question: str
    type: Literal["conceptual", "application", "recall"] = Field(
        description=(
            "conceptual = why it works, application = applying it to a new "
            "case, recall = remembering a definition or fact"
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


class Assessment(BaseModel):
    """Stage 1 output of the Assessment Agent: the generated question set."""

    questions: list[AssessmentQuestion]


class AssessmentResult(BaseModel):
    """Stage 2 output of the Assessment Agent: judgement of ONE learner answer.

    Everything here describes the answer just given, and nothing else. It
    is not a view of the learner's accumulated state: that is
    ConceptProgress, which the learner model derives from results like
    this one.

    The four fields answer four different questions, and are not
    interchangeable:

      score          how well this answer demonstrated correctness
      understanding  the grader's qualitative reading of the same answer
      misconceptions what this answer actually revealed
      feedback       what to tell the learner about this answer

    The Adaptation Agent branches on `understanding`, so it is a closed
    set rather than free text.
    """

    score: float = Field(
        description=(
            "How well this answer demonstrates correctness, from 0.0 "
            "(completely wrong) to 1.0 (fully correct). Continuous "
            "evidence about this answer alone."
        )
    )
    understanding: Literal["mastered", "partial", "struggling"] = Field(
        description=(
            "Qualitative reading of the same answer. Deliberately not "
            "computed from score: the project has no validated score "
            "boundaries, so the grader judges this directly."
        )
    )
    misconceptions: list[str] = Field(
        description=(
            "Specific misunderstandings THIS answer reveals; empty list if "
            "the answer is sound. Never a restatement of misconceptions "
            "already on record — those live in the learner model, and only "
            "it decides whether they stay open or are cleared."
        )
    )
    feedback: str = Field(
        description=(
            "One or two sentences addressed to the learner about this "
            "answer. Not a decision about what to teach next."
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

    Stops at the generated questions: adapting requires an answer, and the
    learner has not given one yet. Their answer arrives as a separate
    request and produces an AdaptationOutcome.
    """

    concept: ConceptAnalysis
    plan: LearningPlan
    visual_explanation: VisualExplanation
    assessment: Assessment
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


class AdaptationOutcome(BaseModel):
    """What the orchestrator hands back once the learner has answered.

    Carries how the learner did, what Mentor decided to do about it, and —
    when the decision called for new teaching — the explanation itself.

    The two actions that ask for more teaching on the same concept are
    carried out: re_explain produces a different explanation, and
    increase_difficulty a more demanding one. move_to_next is returned as
    a decision only, since no next-concept mechanism exists yet, and
    reassess asks for another question rather than another lesson.
    """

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
