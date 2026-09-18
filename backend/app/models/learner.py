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
