"""What Mentor remembers about a learner.

Kept separate from learning.py: that file holds the contracts agents pass
between each other for a single request, whereas these models are state
Mentor accumulates about a person across many requests, built from the
evidence those agents produce.
"""

from typing import Literal

from pydantic import BaseModel, Field

Level = Literal["beginner", "intermediate", "advanced"]

# Mirrors AdaptationDecision.action. Duplicated rather than imported so
# that learning.py's working contracts stay untouched; a test asserts the
# two stay in step, so drift fails loudly instead of silently.
AdaptationAction = Literal[
    "re_explain", "increase_difficulty", "move_to_next", "reassess"
]


class ConceptProgress(BaseModel):
    """How one learner is doing on one concept."""

    concept: str
    mastery_score: float = Field(
        default=0.0, ge=0.0, le=1.0, description="0.0 = no grasp, 1.0 = solid"
    )
    attempts: int = Field(
        default=0, ge=0, description="Evaluated answers on this concept"
    )
    misconceptions: list[str] = Field(
        default_factory=list,
        description="Deduplicated: a misconception seen twice is stored once",
    )
    explanation_strategies_used: list[str] = Field(
        default_factory=list,
        description=(
            "Teaching styles already tried on this learner for this "
            "concept, so Mentor can eventually pick something new"
        ),
    )


class LearningHistory(BaseModel):
    """One evaluated attempt, recorded in the order it happened."""

    concept: str
    score: float = Field(ge=0.0, le=1.0)
    understanding: Literal["struggling", "partial", "mastered"]
    adaptation_action: AdaptationAction
    explanation_style: str | None = None


class LearnerProfile(BaseModel):
    """Everything Mentor currently knows about one learner."""

    learner_id: str
    current_level: Level = "beginner"
    concept_progress: dict[str, ConceptProgress] = Field(default_factory=dict)
    learning_history: list[LearningHistory] = Field(default_factory=list)


class LearnerContext(BaseModel):
    """The part of a learner's experience that may inform a NEW concept.

    This type is the enforcement mechanism for one rule: what a learner
    knows about Binary Search must not colour how Heaps get taught. It has
    no field capable of holding another concept's mastery score,
    misconceptions or attempt count, so that evidence cannot reach a new
    concept's lesson even by accident — the separation does not depend on
    remembering to filter it out when building a prompt.

    Everything here is either the learner's overall level or a pattern
    actually observed across their history. Nothing is inferred about how
    they supposedly prefer to learn.
    """

    current_level: Level
    concepts_studied: list[str] = Field(
        default_factory=list,
        description="Names only of concepts attempted before — never their scores",
    )
    explanation_styles_used: list[str] = Field(
        default_factory=list,
        description="Teaching styles this learner has already been shown",
    )
    styles_that_led_to_mastery: list[str] = Field(
        default_factory=list,
        description="Styles in use on attempts graded 'mastered'",
    )
    styles_that_led_to_struggling: list[str] = Field(
        default_factory=list,
        description="Styles in use on attempts graded 'struggling'",
    )

    def has_prior_experience(self) -> bool:
        """Whether this learner has any history worth telling an agent about.

        False for someone brand new, which lets agents fall back to their
        original unpersonalized behaviour rather than describing a learner
        Mentor knows nothing about.
        """
        return bool(self.concepts_studied or self.explanation_styles_used)
