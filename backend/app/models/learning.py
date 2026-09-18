"""Shared data contracts passed between agents.

Each agent takes one of these in and/or hands one of these off to the next
agent or to the orchestrator. Keeping them here (rather than defined inside
each agent module) means an agent can depend on another agent's output type
without importing that agent's prompt/call logic.
"""

from typing import Literal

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
    """Stage 2 output of the Assessment Agent: judgement of one learner answer.

    The Adaptation Agent will branch on `understanding`, so it is a closed
    set rather than free text.
    """

    score: float = Field(
        description="0.0 = completely wrong, 1.0 = fully correct"
    )
    understanding: Literal["mastered", "partial", "struggling"]
    misconceptions: list[str] = Field(
        description=(
            "Specific misunderstandings this answer reveals; empty list if "
            "the answer is sound"
        )
    )
    feedback: str = Field(
        description="One or two sentences addressed directly to the learner"
    )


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
    when the decision was to re-teach — the replacement explanation itself.

    Only the re_explain branch is carried out. increase_difficulty and
    move_to_next are returned as decisions for the caller to drive, since
    acting on them means choosing new material rather than re-teaching the
    same concept.
    """

    result: AssessmentResult
    decision: AdaptationDecision
    learner: LearnerProfile = Field(
        description="The learner's profile after recording this attempt"
    )
    next_visual_explanation: VisualExplanation | None = Field(
        default=None,
        description=(
            "A fresh explanation targeting the learner's misconception. "
            "Present only when the decision was re_explain."
        ),
    )
