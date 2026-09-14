"""Shared data contracts passed between agents.

Each agent takes one of these in and/or hands one of these off to the next
agent or to the orchestrator. Keeping them here (rather than defined inside
each agent module) means an agent can depend on another agent's output type
without importing that agent's prompt/call logic.
"""

from typing import Literal

from pydantic import BaseModel, Field


class ConceptAnalysis(BaseModel):
    """Output of the Concept Analysis Agent: what the learner needs to understand."""

    concept: str = Field(description="The core concept name, title-cased")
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


class LearningSession(BaseModel):
    """Combined result the orchestrator hands back for one learner request."""

    concept: ConceptAnalysis
    plan: LearningPlan
    visual_explanation: VisualExplanation
