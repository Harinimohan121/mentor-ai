from pydantic import BaseModel, Field

from app.services.gemini import generate_structured

SYSTEM_INSTRUCTION = (
    "You are the Concept Analysis Agent inside Mentor AI, a multi-agent "
    "platform for adaptive visual learning. Given a topic or question from "
    "a learner, break it down into a structured concept map instead of a "
    "prose explanation. Other agents (visualizer, quiz generator, tutor) "
    "will consume your output directly, so keep entries short, concrete, "
    "and non-overlapping."
)


class ConceptAnalysis(BaseModel):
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


def analyze_concept(prompt: str) -> ConceptAnalysis:
    """Ask Gemini to analyze a topic/question into a structured concept map."""
    return generate_structured(
        prompt=prompt,
        schema=ConceptAnalysis,
        system_instruction=SYSTEM_INSTRUCTION,
    )
