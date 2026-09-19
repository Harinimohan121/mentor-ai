"""The Assessment Agent: did the learner actually understand?

Two stages, deliberately separate calls:
  1. create_assessment()    — generate a multiple-choice set for a concept
  2. evaluate_assessment()  — read one completed sitting

Stage 2 is split between arithmetic and judgement, and only the judgement
is a model call. Which option was selected and whether it matches the key
are facts, marked in Python by grade_submission(); what the pattern of
right and wrong means is a reading, and that is what this agent is asked
for. A model given the chance to count is a model given the chance to
miscount.

Stage 2's output is what the Adaptation Agent will branch on.
"""

from app.models.learner import ConceptLearningContext
from app.models.learning import (
    Assessment,
    AssessmentJudgement,
    AssessmentResult,
    AssessmentReview,
    ConceptAnalysis,
    ConceptExplanation,
    LearningPlan,
    MAX_QUESTIONS,
    VisualExplanation,
    validate_assessment,
    validate_assessment_result,
)
from app.services.gemini import generate_structured

GENERATE_SYSTEM_INSTRUCTION = (
    "You are the Assessment Agent inside Mentor AI, a multi-agent platform "
    "for adaptive visual learning. You receive a concept analysis, the "
    "written explanation and the visual explanation the learner worked "
    "through, and the plan used to teach them. Your job is to write "
    "multiple-choice questions that check genuine understanding of what "
    "was actually taught — not trivia, and not questions answerable by "
    "matching words against the explanation text.\n\n"
    "A good question here has a right answer that only someone who "
    "understands the idea can pick. A bad one can be answered by "
    "elimination, by picking the longest option, or by remembering a "
    "phrase. Write distractors that a learner who half understands would "
    "genuinely choose — each wrong option should correspond to a specific "
    "plausible misunderstanding, not be obvious filler.\n\n"
    "Keep every question to one sentence and match the difficulty to the "
    "concept's level."
)

QUESTION_SET_RULES = (
    "\n\nWHAT TO PRODUCE"
    f"\n- Write {MAX_QUESTIONS} questions where the concept has enough in "
    "it to support that many distinct ones. Write fewer for a genuinely "
    f"small concept. Never write more than {MAX_QUESTIONS}: anything "
    "beyond that is discarded unread."
    "\n- Give every question four options with ids A, B, C and D, and "
    "exactly one correct answer."
    "\n- Set correct_option_id to the id of the correct option. Check it "
    "matches the option you actually intend — a question whose key points "
    "at the wrong option teaches the learner the wrong thing."
    "\n- Write answer_explanation for every question: one or two "
    "sentences on why the correct option is correct. The learner reads it "
    "after submitting, so make it teach, not just assert."
    "\n\nCOVER DIFFERENT KINDS OF UNDERSTANDING"
    "\nDo not make every question a definition question. Across the set, "
    "mix:"
    "\n- conceptual — why the concept works the way it does"
    "\n- application — using it on a case not shown in the teaching"
    "\n- reasoning — following a consequence through, or spotting why "
    "something would fail"
    "\n- prediction — saying what a given input actually produces"
    "\n- recall — at most one, and only where a fact genuinely matters"
    "\nSet each question's type to the kind it actually is."
    "\n\nOrder the questions so the set builds: start with what the "
    "concept is, end with applying or reasoning about it."
)


EVALUATE_SYSTEM_INSTRUCTION = (
    "You are the Assessment Agent inside Mentor AI, reading one completed "
    "multiple-choice assessment about a concept. The marking is already "
    "done and is not yours to revisit: you are told which questions were "
    "right and which were wrong. Your job is to read what that pattern "
    "means.\n\n"
    "WHICH questions went wrong matters more than how many. Four right "
    "out of five is a different situation depending on whether the fifth "
    "was an edge case or the central idea. Look at the specific wrong "
    "option the learner chose — each distractor stands for a particular "
    "misunderstanding, and the one they picked is the evidence for what "
    "they actually think.\n\n"
    "Name any specific misconception the wrong choices reveal, since a "
    "later agent uses those to decide what to re-teach; leave "
    "misconceptions empty when the attempt reveals none. Base them on the "
    "options actually chosen, not on what a learner at this level "
    "typically gets wrong — an invented misconception sends the next "
    "lesson after a problem this learner does not have.\n\n"
    "Set understanding from the whole attempt: mastered when the answers "
    "show the idea is in place, partial when some of it is and some is "
    "not, struggling when the central idea is missing. Judge it from the "
    "answers in front of you rather than from the proportion alone — a "
    "learner can get most questions right and still miss the point of the "
    "concept, and the reverse happens too.\n\n"
    "Keep feedback short, specific and encouraging, addressed directly to "
    "the learner. Say what they have got and what is worth another look. "
    "Never blank, and never a list of which numbers they got wrong — they "
    "can already see that."
)


def create_assessment(
    concept: ConceptAnalysis,
    plan: LearningPlan,
    visual_explanation: VisualExplanation,
    explanation: ConceptExplanation | None = None,
    concept_context: ConceptLearningContext | None = None,
) -> Assessment:
    """Generate a multiple-choice set checking understanding of a taught concept.

    `explanation` is the written explanation the learner may have read
    instead of watching the visual. Both are supplied because the learner
    chooses which to work through and Mentor does not know which they
    picked, so the questions have to be answerable from either.

    `concept_context` is supplied only when this learner has attempted
    this same concept before. It lets the questions check whether an
    earlier misconception has since been resolved, which is the only way
    Mentor finds out — a re-explanation alone proves nothing.

    The set is validated before it is returned: capped at MAX_QUESTIONS,
    and rejected outright if any question cannot be marked.
    """
    if concept_context is not None:
        concept_context.ensure_is_about(concept.concept_id)

    prompt = (
        "Write a multiple-choice assessment for a learner who has just "
        "been taught this concept:\n\n"
        f"Concept analysis:\n{concept.for_prompt()}\n\n"
        f"Learning plan:\n{plan.model_dump_json(indent=2)}\n\n"
        f"Visual explanation:\n{visual_explanation.model_dump_json(indent=2)}"
    )

    if explanation is not None:
        prompt += (
            f"\n\nWritten explanation:\n{explanation.model_dump_json(indent=2)}"
            "\n\nThe learner worked through EITHER the written explanation "
            "or the visual one, and you are not told which. Every question "
            "must be answerable by someone who understood the concept from "
            "either of them, so do not ask about a detail that appears in "
            "only one."
        )

    prompt += QUESTION_SET_RULES

    if concept_context is not None:
        prompt += (
            "\n\nRESUMED-CONCEPT ASSESSMENT CONTEXT\n"
            "This learner has studied this concept before. What follows is "
            "historical evidence from those earlier attempts. It describes "
            "what was true then, NOT what the learner understands now — "
            "they may well have resolved it since."
            f"\n- Score at their last attempt: "
            f"{concept_context.previous_mastery_score}"
            f"\n- Attempts so far: {concept_context.previous_attempts}"
        )
        if concept_context.previous_understanding:
            prompt += (
                "\n- How the last attempt was graded: "
                f"{concept_context.previous_understanding}"
            )
        if concept_context.active_misconceptions:
            prompt += (
                "\n- Misconceptions observed before and not yet disproved:\n"
                + "\n".join(
                    f"  * {text}"
                    for text in concept_context.active_misconceptions
                )
            )
        prompt += (
            "\n\nUse this to decide what is worth checking again. Include "
            "at least one question able to reveal whether an important "
            "misconception listed above has actually been resolved — a "
            "question the learner answers differently depending on whether "
            "they now understand it. The natural way to build one is to "
            "make the misconception itself one of the wrong options, so "
            "choosing it is direct evidence they still hold it. Word such "
            "questions neutrally: never state or hint at what the learner "
            "previously got wrong, and never imply they are still wrong. "
            "Keep assessing the concept broadly too; most questions should "
            "cover the concept as a whole rather than past errors."
            "\n\nFor each question written to check one of the "
            "misconceptions listed above, set its misconception_target to "
            "that misconception's text copied EXACTLY as written above, "
            "character for character. Do not paraphrase, shorten or "
            "reword it — it is matched literally, and an altered copy "
            "matches nothing. Leave misconception_target null on every "
            "other question. It is internal bookkeeping and is never "
            "shown to the learner."
        )

    assessment = generate_structured(
        prompt=prompt,
        schema=Assessment,
        system_instruction=GENERATE_SYSTEM_INSTRUCTION,
    )
    return validate_assessment(assessment)


def _review_block(review: AssessmentReview) -> str:
    """Render the marked assessment as the evidence to be read.

    Laid out question by question with the chosen option's text spelled
    out, not just its id. Which letter was picked means nothing; what
    that option said is the whole signal.
    """
    lines = [
        "\n\nTHE COMPLETED ASSESSMENT — already marked",
        f"The learner answered {review.correct_count} of "
        f"{review.total_questions} correctly. The marking below is final.",
    ]

    for outcome in review.outcomes:
        by_id = {option.id: option.text for option in outcome.options}
        verdict = "CORRECT" if outcome.is_correct else "INCORRECT"
        lines.append(f"\nQuestion {outcome.number} — {verdict}")
        lines.append(f"  Asked: {outcome.question}")

        if outcome.selected_option_id is None:
            lines.append(
                "  The learner left this unanswered, which is evidence of "
                "nothing in particular — do not read a misunderstanding "
                "into a blank."
            )
        else:
            lines.append(
                f"  They chose: {by_id.get(outcome.selected_option_id, '?')}"
            )

        if not outcome.is_correct:
            lines.append(
                f"  The correct answer was: "
                f"{by_id.get(outcome.correct_option_id, '?')}"
            )
            lines.append(f"  Why: {outcome.answer_explanation}")

    return "\n".join(lines)


def evaluate_assessment(
    concept: ConceptAnalysis, review: AssessmentReview
) -> AssessmentResult:
    """Read one marked assessment into a judgement about the attempt.

    Takes the review rather than the assessment, and that is the same
    withholding the single-answer version did for one question: the
    review carries no misconception_target. Telling the grader which
    misconception a question was probing for would prime it to report
    exactly that, so a learner who had actually resolved it would still
    be marked as holding it — and the resolution signal that field exists
    to produce would be worthless.

    score comes from the review, not from the model. The model supplies
    understanding, misconceptions and feedback; the proportion correct is
    arithmetic and is already settled.

    The assembled result is validated before being returned, so nothing
    downstream ever sees a grade that breaks the contract.
    """
    prompt = (
        "Read how this learner did on the assessment below.\n\n"
        f"CONCEPT BEING TESTED\n{concept.for_prompt()}"
        + _review_block(review)
        + (
            "\n\nWHAT TO RETURN"
            "\n- understanding: your reading of the attempt as a whole."
            "\n- misconceptions: what the wrong choices actually reveal, "
            "in the learner's terms. Empty list if nothing specific "
            "showed up. Do not restate the question they got wrong — name "
            "the belief behind the option they picked."
            "\n- feedback: a few sentences to the learner about this "
            "attempt."
            "\nDo not restate the score or the tally; both are already "
            "known and shown."
        )
    )

    judgement = generate_structured(
        prompt=prompt,
        schema=AssessmentJudgement,
        system_instruction=EVALUATE_SYSTEM_INSTRUCTION,
    )

    result = AssessmentResult(
        score=review.score,
        understanding=judgement.understanding,
        misconceptions=judgement.misconceptions,
        feedback=judgement.feedback,
    )
    return validate_assessment_result(result)
