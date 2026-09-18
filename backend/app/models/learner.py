"""What Mentor remembers about a learner.

Kept separate from learning.py: that file holds the contracts agents pass
between each other for a single request, whereas these models are state
Mentor accumulates about a person across many requests, built from the
evidence those agents produce.
"""

from typing import Literal

from pydantic import BaseModel, Field

from app.models.identity import normalize_text

Level = Literal["beginner", "intermediate", "advanced"]

# Mirrors AdaptationDecision.action. Duplicated rather than imported so
# that learning.py's working contracts stay untouched; a test asserts the
# two stay in step, so drift fails loudly instead of silently.
AdaptationAction = Literal[
    "re_explain", "increase_difficulty", "move_to_next", "reassess"
]


def _match_key(text: str) -> str:
    """Comparison form for misconception text — never used for display.

    Misconception descriptions are Gemini output, so the same one comes
    back with different casing or spacing. Deliberately nothing
    cleverer than formatting: no similarity scoring, so two
    differently-worded descriptions of the same misunderstanding stay
    separate records.

    Concepts no longer use this — they have a canonical concept_id.
    """
    return normalize_text(text)


class MisconceptionRecord(BaseModel):
    """One misunderstanding, and what the evidence says about it now.

    `status` is a claim about assessment evidence, not about the
    learner's mind: 'resolved' means an answer to a question that
    deliberately targeted this misconception showed no sign of it, and
    'active' means it has been demonstrated and not since disproved.
    Never inferred from silence — a misconception the learner simply was
    not asked about keeps whatever status it had.
    """

    misconception: str = Field(
        description="Wording as first observed; kept for display"
    )
    status: Literal["active", "resolved"] = "active"
    first_observed_attempt: int = Field(
        description="Attempt number on which this was first demonstrated"
    )
    last_checked_attempt: int | None = Field(
        default=None,
        description=(
            "Attempt on which a question deliberately targeted this. "
            "None means it has never been explicitly re-checked."
        ),
    )


class ConceptProgress(BaseModel):
    """How one learner is doing on one concept."""

    concept_id: str = Field(
        description="Canonical identity; the key this record is stored under"
    )
    concept: str = Field(description="Display name as the agent first wrote it")
    mastery_score: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description=(
            "Accumulated estimate of demonstrated understanding, weighted "
            "toward recent attempts. Not a raw assessment score, and not a "
            "claim about what the learner actually knows."
        ),
    )
    attempts: int = Field(
        default=0, ge=0, description="Evaluated answers on this concept"
    )
    misconceptions: list[MisconceptionRecord] = Field(
        default_factory=list,
        description=(
            "One record per distinct misunderstanding, active or resolved. "
            "Deduplicated: a misconception seen twice updates its record "
            "rather than adding a second."
        ),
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

    concept_id: str = Field(description="Canonical identity of the concept")
    concept: str = Field(description="Display name, for reading the history")
    score: float = Field(
        ge=0.0, le=1.0, description="What this single attempt scored"
    )
    mastery_after_attempt: float = Field(
        ge=0.0,
        le=1.0,
        description=(
            "The accumulated mastery estimate once this attempt was folded "
            "in. Stored so progression is readable without replaying the "
            "update formula over every past score."
        ),
    )
    understanding: Literal["struggling", "partial", "mastered"]
    adaptation_action: AdaptationAction
    explanation_style: str | None = None


class LearnerProfile(BaseModel):
    """Everything Mentor currently knows about one learner."""

    learner_id: str
    current_level: Level = "beginner"
    concept_progress: dict[str, ConceptProgress] = Field(default_factory=dict)
    learning_history: list[LearningHistory] = Field(default_factory=list)


class ConceptLearningContext(BaseModel):
    """Evidence from this learner's previous attempts at ONE concept.

    Only ever built for the concept about to be taught, so unlike
    LearnerContext it may carry mastery, misconceptions and attempt
    counts — for that concept and no other. `concept` names which one,
    so a mismatch can be caught rather than silently teaching one
    concept using another's evidence.

    Every field is `previous_*` on purpose. This is a record of what
    happened last time, not a claim about what the learner knows now: a
    misconception here may well have been overcome, and mastery must be
    re-established by the new assessment rather than assumed.
    """

    concept_id: str = Field(
        description="Canonical identity this evidence belongs to"
    )
    concept: str = Field(description="Display name, for use in prompts")
    previous_mastery_score: float = Field(
        description="Score at the last assessment — historical, not current"
    )
    previous_attempts: int
    active_misconceptions: list[str] = Field(
        default_factory=list,
        description=(
            "Demonstrated and not since disproved by a targeted question. "
            "Still worth checking — not proof the learner holds them now."
        ),
    )
    resolved_misconceptions: list[str] = Field(
        default_factory=list,
        description=(
            "A targeted question found no sign of these. Historical record "
            "only; they are not current learning gaps."
        ),
    )
    previous_explanation_strategies: list[str] = Field(
        default_factory=list,
        description="Teaching styles already tried on this concept",
    )
    previous_understanding: Literal["struggling", "partial", "mastered"] | None = (
        Field(default=None, description="Grade of the most recent attempt")
    )
    previous_adaptation_actions: list[AdaptationAction] = Field(
        default_factory=list,
        description="What Mentor decided to do after earlier attempts",
    )

    def ensure_is_about(self, concept_id: str) -> None:
        """Raise unless this evidence belongs to `concept_id`.

        Compares canonical identities, not display names. Agents that
        accept concept context call this before using it, so wiring one
        concept's history into another concept's lesson fails loudly
        instead of quietly teaching or testing the wrong thing.
        Unreachable in the normal flow — it exists so a later change
        cannot silently break the separation.
        """
        if self.concept_id != concept_id:
            raise ValueError(
                f"concept context is for {self.concept_id!r} but is being "
                f"used for {concept_id!r} — one concept's evidence must "
                "never be used for another"
            )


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
