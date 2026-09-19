"""The Concept Explanation Agent: what does this concept actually mean?

A narrow job, deliberately. Three other agents already answer the
neighbouring questions and this one must not drift into any of them:

  Concept Analysis     which concept does the learner need?
  Concept Explanation  what does that concept mean?          <- here
  Learning Planner     how should THIS learner be taught it?
  Visual Explanation   what does it look like as a diagram?

So this agent explains the subject, not the learner. It is given the
learner's level and history only to pitch the writing, never to reason
about what they get wrong — the Planner owns teaching strategy and the
Adaptation Agent owns what to do about mistakes.
"""

from app.models.learner import ConceptLearningContext, LearnerContext
from app.models.learning import (
    ConceptAnalysis,
    ConceptExplanation,
    validate_concept_explanation,
)
from app.services.gemini import generate_structured

SYSTEM_INSTRUCTION = (
    "You are the Concept Explanation Agent inside Mentor AI, a "
    "multi-agent platform for adaptive visual learning. You receive a "
    "structured concept analysis from the Concept Analysis Agent, and "
    "you write the explanation the learner reads. Explain the concept "
    "itself: what it is, what problem it solves, the one idea it turns "
    "on, how it actually works, a worked example, and what is worth "
    "knowing about its behaviour and cost.\n\n"
    "Write for someone meeting the idea for the first time. Plain "
    "language, short sentences, no jargon that you have not just "
    "explained. Be specific rather than general — 'it halves the "
    "remaining range each time' teaches something, 'it is very "
    "efficient' does not. Stay accurate: where a concept depends on a "
    "condition, say so and say why that condition is needed.\n\n"
    "Every section must earn its place. This is a page a learner reads "
    "in a couple of minutes, not a textbook chapter and not a "
    "definition."
)

WRITING_RULES = (
    "\n\nHOW TO FILL EACH SECTION"
    "\n- overview: two to four sentences. What this concept IS, said "
    "plainly enough that someone who has never heard of it now has a "
    "rough picture."
    "\n- why_it_matters: the problem it solves. What would you have to "
    "do instead, and why is that worse?"
    "\n- key_idea: the single insight the whole concept rests on. One or "
    "two sentences. If a learner remembers only this, they should be "
    "able to rebuild most of the rest."
    "\n- how_it_works: three to six ordered points walking through how "
    "it operates. Where the concept depends on a precondition, raise it "
    "at the point it matters and explain why it is required — do not "
    "leave it as an unexplained rule."
    "\n- example: one small worked example with real values, short "
    "enough to follow in a few lines. Show what happens, not just what "
    "the answer is."
    "\n- important_points: two to five things worth knowing — the cost "
    "or complexity and WHY it comes out that way, the conditions it "
    "needs, what breaks without them, and traps learners fall into."
    "\n\nDo not number the entries yourself; they are displayed in order. "
    "Do not repeat the same sentence across sections. Do not write a "
    "closing summary — there is no section for one."
)

OUTPUT_BOUNDARY = (
    "\n\nBOUNDARIES"
    "\n- The learner reads this directly. Do not mention Mentor, agents, "
    "prompts, internal fields, or that you are a language model."
    "\n- Do not quote the learner's history back at them, tell them what "
    "they previously got wrong, or guess at what they find hard."
    "\n- Do not design the lesson, choose a teaching strategy, or set "
    "questions. Other agents do that. Explain the concept."
)


def _pitch_block(
    learner_context: LearnerContext,
    concept_context: ConceptLearningContext | None,
) -> str:
    """How to pitch the writing — level and prior exposure, nothing more.

    Kept deliberately thin next to the Planner's version of the same
    idea. The Planner is choosing a teaching strategy from evidence, so
    it needs mastery scores, misconceptions and which styles worked.
    This agent is choosing a register, so it gets the level, whether the
    concept is new to this learner, and nothing it could use to start
    diagnosing them.
    """
    block = (
        "\n\nWHO IS READING THIS"
        f"\n- Their overall level so far: {learner_context.current_level}. "
        "Pitch the language there; do not change what the concept is."
    )

    if concept_context is None:
        block += (
            "\n- This concept is new to them. Assume no familiarity with "
            "it beyond its prerequisites."
        )
    else:
        block += (
            "\n- They have read about this concept before, so a bare "
            "restatement will not help. Explain it properly again, but "
            "lead with the substance rather than a gentle introduction, "
            "and make the mechanism concrete. Do not refer to the earlier "
            "attempt or to how it went."
        )

    return block


def create_concept_explanation(
    concept: ConceptAnalysis,
    learner_context: LearnerContext | None = None,
    concept_context: ConceptLearningContext | None = None,
) -> ConceptExplanation:
    """Ask Gemini to explain what a concept means, in structured sections.

    `learner_context` and `concept_context` adjust how the explanation is
    pitched, not what it claims. Omitted — as a single-agent debug call
    would — the prompt is the unpersonalized one.

    The explanation is validated before being returned, so a degenerate
    one fails here rather than reaching a learner as a page of empty
    headings.
    """
    if concept_context is not None:
        concept_context.ensure_is_about(concept.concept_id)

    prompt = (
        "Explain this concept to the learner who asked about it.\n\n"
        f"CONCEPT TO EXPLAIN\n{concept.for_prompt()}"
        "\n\nThe learning objective above is what this explanation has to "
        "leave the learner able to do. Aim every section at it."
    )

    if learner_context is not None:
        prompt += _pitch_block(learner_context, concept_context)

    prompt += WRITING_RULES + OUTPUT_BOUNDARY

    explanation = generate_structured(
        prompt=prompt,
        schema=ConceptExplanation,
        system_instruction=SYSTEM_INSTRUCTION,
    )
    return validate_concept_explanation(explanation)
