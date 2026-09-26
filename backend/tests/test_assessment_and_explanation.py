"""Tests for the structured concept explanation and the MCQ assessment.

Two capabilities, sharing a file because they meet at the same place: an
assessment now checks understanding of an explanation the learner may
have read instead of watched.

The rules under test:

  - an explanation is a set of written sections, not a paragraph
  - a learner is asked at most five questions, and never shown the key
  - a whole sitting is one attempt, marked in Python, read by the grader
  - a skipped question is evidence of nothing

No Gemini calls. The agents are replaced with stubs that record what they
were handed, so these verify contracts and orchestration rather than
model output.

Run:  .venv/Scripts/python.exe tests/test_assessment_and_explanation.py
"""

import json
import os
import pathlib
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.agents import adaptation as adaptation_agent
from app.agents import assessment as assessment_agent
from app.agents import concept_explanation as explanation_agent
from app.models.learner import ConceptLearningContext
from app.models.learning import (
    AdaptationDecision,
    AnswerOption,
    Assessment,
    AssessmentInvalid,
    AssessmentJudgement,
    AssessmentQuestion,
    AssessmentResult,
    AssessmentSubmission,
    AssessmentSubmissionInvalid,
    ConceptAnalysis,
    ConceptExplanation,
    ConceptExplanationInvalid,
    LearningPlan,
    LessonElement,
    LessonScene,
    MAX_QUESTIONS,
    SubmittedAnswer,
    VisualElement,
    VisualExplanation,
    VisualLesson,
    VisualStep,
    grade_submission,
    validate_assessment,
    validate_concept_explanation,
)
from app.models.video import LessonVideo
from app.orchestration import orchestrator
from app.services import assessment_store, learner_model
from app.services.assessment_store import UnknownAssessment
from app.services.learner_model import reset

REPO = pathlib.Path(__file__).resolve().parents[2]

# --------------------------------------------------------------------------
# fixtures
# --------------------------------------------------------------------------

captured: dict = {}


def concept(name="Binary Search"):
    return ConceptAnalysis(
        concept=name,
        difficulty="beginner",
        prerequisites=["Arrays"],
        subtopics=["Halving the range"],
        learning_objective=f"Understand {name}.",
    )


def plan(style="example-driven"):
    return LearningPlan(
        steps=["step one", "step two"], explanation_style=style,
        estimated_steps=2,
    )


def visual(title="Stub visual"):
    return VisualExplanation(
        visual_type="array", title=title, description="Stub.",
        steps=[
            VisualStep(
                step=1,
                elements=[VisualElement(value="1", state="default")],
                explanation="Stub step.",
            )
        ],
    )


def lesson(title="Stub lesson"):
    """What the visual agent produces now; visual() is its projection."""
    return VisualLesson(
        title=title,
        introduction="A stub introduction to the stub lesson.",
        scenes=[
            LessonScene(
                scene_id="setup",
                purpose="setup",
                elements=[LessonElement(id="cell_1", kind="array", value="1")],
                caption="Stub caption.",
                narration="A stub narration for the first scene.",
            ),
            LessonScene(
                scene_id="step",
                purpose="step",
                elements=[
                    LessonElement(
                        id="cell_1", kind="array", value="1",
                        state="highlighted",
                    )
                ],
                caption="Stub caption two.",
                narration="A stub narration for the second scene.",
            ),
        ],
    )


def explanation(title="Binary Search"):
    """A ConceptExplanation that clears the real validator."""
    return ConceptExplanation(
        title=title,
        overview=(
            "Binary search finds a value in a sorted list by repeatedly "
            "halving the range it still has to consider."
        ),
        why_it_matters=(
            "Checking every element in turn is slow on large inputs, and "
            "this removes most of the work at every step."
        ),
        key_idea=(
            "Comparing against the middle element tells you which half the "
            "target cannot be in, so that half can be discarded."
        ),
        how_it_works=[
            "Look at the element in the middle of the range.",
            "Compare it with the target to learn which half to keep.",
            "Repeat on the half that remains until nothing is left.",
        ],
        example=(
            "Searching for 7 in 2, 4, 7, 9: the middle is 4, 7 is larger, "
            "so only 7 and 9 remain."
        ),
        important_points=[
            "The list has to be sorted or the discarded half may hold it.",
            "Halving each time is why the cost grows as log n.",
        ],
    )


def options(correct_text="The correct account"):
    return [
        AnswerOption(id="A", text=correct_text),
        AnswerOption(id="B", text="A plausible but wrong account"),
        AnswerOption(id="C", text="Another plausible but wrong account"),
        AnswerOption(id="D", text="A third plausible but wrong account"),
    ]


def question(text="Why?", target=None, correct="A", type="conceptual"):
    return AssessmentQuestion(
        question=text,
        options=options(),
        correct_option_id=correct,
        answer_explanation="Because the range halves at every comparison.",
        type=type,
        difficulty="beginner",
        misconception_target=target,
    )


def assessment_of(count=5, targets=()):
    """A set of `count` distinct questions, with optional targets by index."""
    by_index = dict(targets)
    return Assessment(
        questions=[
            question(f"Question {n}?", target=by_index.get(n))
            for n in range(1, count + 1)
        ]
    )


def result(score=0.4, understanding="partial", misconceptions=()):
    return AssessmentResult(
        score=score, understanding=understanding,
        misconceptions=list(misconceptions), feedback="stub feedback",
    )


def decision(action="re_explain", style=None, difficulty="beginner",
             target=None):
    return AdaptationDecision(
        action=action, reason="stub reason", target_misconception=target,
        new_explanation_style=style, difficulty=difficulty,
    )


def submission(assessment_id, picks):
    """picks maps question number -> option id, or None for unanswered."""
    return AssessmentSubmission(
        assessment_id=assessment_id,
        answers=[
            SubmittedAnswer(number=number, selected_option_id=choice)
            for number, choice in picks.items()
        ],
    )


def mark(assessment, picks):
    return grade_submission(assessment, submission("t", picks))


def install_stubs(concept_name="Binary Search"):
    """Swap every agent the orchestrator calls for a recording stub."""
    captured.clear()
    assessment_store.reset()

    def _analyze(prompt):
        return concept(concept_name)

    def _explain(c, learner_context=None, concept_context=None):
        captured["explain_context"] = learner_context
        captured["explain_concept_context"] = concept_context
        return explanation(c.concept)

    def _plan(c, learner_context=None, concept_context=None,
              raise_difficulty_to=None, reteach_misconception=None,
              avoid_explanation_style=None):
        return plan()

    # Stands in for create_visual_lesson: the orchestrator asks for the
    # lesson and projects the frames itself.
    def _visual(c, p, explanation_style=None, target_misconception=None,
                difficulty=None, adaptation_action=None):
        captured["visual_calls"] = captured.get("visual_calls", 0) + 1
        return lesson(f"generated for {adaptation_action}")

    def _assessment(c, p, v, explanation=None, concept_context=None):
        captured["assessment_explanation"] = explanation
        built = captured.get("stub_assessment") or assessment_of(5)
        captured["assessment_built"] = built
        return built

    def _evaluate(c, review):
        captured["evaluate_review"] = review
        return captured.get("stub_result", result())

    def _adapt(c, p, v, r, concept_context=None):
        captured["adapt_result"] = r
        return captured.get("stub_decision", decision())

    def _video(lesson, learner_id=None):
        captured["video_calls"] = captured.get("video_calls", 0) + 1
        captured["video_lesson"] = lesson
        return LessonVideo(
            job_id="stub-video", status="ready",
            video_url="/videos/stub-video.mp4", duration_seconds=4.0,
        )

    orchestrator.request_lesson_video = _video
    orchestrator.analyze_concept = _analyze
    orchestrator.create_concept_explanation = _explain
    orchestrator.create_learning_plan = _plan
    orchestrator.create_visual_lesson = _visual
    orchestrator.create_assessment = _assessment
    orchestrator.evaluate_assessment = _evaluate
    orchestrator.decide_adaptation = _adapt


def start(learner_id="L001"):
    return orchestrator.build_learning_session(learner_id, "Explain it")


def answer_all(learner_id, session, picks=None):
    """Submit the session's assessment, answering everything unless told."""
    if picks is None:
        picks = {q.number: "A" for q in session.assessment.questions}
    return orchestrator.process_assessment_submission(
        learner_id, session.concept, session.plan, session.visual_explanation,
        submission(session.assessment.assessment_id, picks),
    )


def rejects(call, exception, fragment):
    """Assert `call` is refused by `exception`, for the stated reason."""
    try:
        call()
    except exception as exc:
        assert fragment in str(exc), (fragment, str(exc))
    else:
        raise AssertionError(f"expected rejection: {fragment}")


def prompt_from(module, call, value):
    """Run `call` with the model stubbed out, and return the prompt sent."""
    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent["prompt"] = prompt
        sent["system_instruction"] = system_instruction
        return value

    original = module.generate_structured
    module.generate_structured = _capture
    try:
        call()
    finally:
        module.generate_structured = original
    return sent


# --------------------------------------------------------------------------
# the concept explanation
# --------------------------------------------------------------------------

def test_explanation_carries_every_section():
    """The contract is a set of named sections, and all of them are filled."""
    written = explanation_agent.validate_concept_explanation(explanation())
    for field in ("title", "overview", "why_it_matters", "key_idea",
                  "example"):
        assert getattr(written, field).strip(), field
    assert written.how_it_works
    assert written.important_points


def test_explanation_is_more_than_a_paragraph():
    """The point of the change: not four lines, and not one prose blob."""
    written = explanation()

    # a walkthrough, not a single sentence in a list
    assert len(written.how_it_works) >= 3
    assert len(written.important_points) >= 2

    # the sections say different things rather than restating one another
    sections = [written.overview, written.why_it_matters, written.key_idea,
                written.example]
    assert len(set(sections)) == len(sections)

    # and it is substantially longer than the single paragraph it replaced
    total = sum(len(section) for section in sections)
    total += sum(len(point) for point in written.how_it_works)
    total += sum(len(point) for point in written.important_points)
    assert total > 500, total


def test_a_short_prose_field_is_rejected():
    """A placeholder must fail here rather than reach the learner."""
    thin = explanation().model_copy(update={"key_idea": "It is fast."})
    rejects(lambda: validate_concept_explanation(thin),
            ConceptExplanationInvalid, "too short")


def test_an_empty_section_is_rejected():
    for field in ("overview", "why_it_matters", "key_idea", "example"):
        blank = explanation().model_copy(update={field: "   "})
        rejects(lambda b=blank: validate_concept_explanation(b),
                ConceptExplanationInvalid, "must not be empty")


def test_a_blank_title_is_rejected_but_a_short_one_is_not():
    """A title is a heading; 'Heaps' is a good one and must not be refused."""
    short = explanation().model_copy(update={"title": "Heaps"})
    assert validate_concept_explanation(short).title == "Heaps"

    rejects(lambda: validate_concept_explanation(
        explanation().model_copy(update={"title": "  "})),
        ConceptExplanationInvalid, "title must not be empty")


def test_a_one_point_walkthrough_is_rejected():
    """how_it_works exists so the mechanism is broken down, not summarised."""
    collapsed = explanation().model_copy(
        update={"how_it_works": ["It halves the range."]}
    )
    rejects(lambda: validate_concept_explanation(collapsed),
            ConceptExplanationInvalid, "at least 3 expected")


def test_a_blank_list_entry_is_rejected():
    padded = explanation().model_copy(
        update={"important_points": ["It has a cost.", "  "]}
    )
    rejects(lambda: validate_concept_explanation(padded),
            ConceptExplanationInvalid, "is blank")


def test_the_agent_validates_before_returning():
    """A degenerate explanation fails in the agent, not in the browser."""
    thin = ConceptExplanation(
        title="Binary Search", overview="It searches.", why_it_matters="Speed.",
        key_idea="Halving.", how_it_works=["Halve."], example="2, 4, 7.",
        important_points=["Sorted."],
    )
    rejects(
        lambda: prompt_from(
            explanation_agent,
            lambda: explanation_agent.create_concept_explanation(concept()),
            thin,
        ),
        ConceptExplanationInvalid,
        "too short",
    )


def test_the_explanation_prompt_is_about_the_concept_not_the_learner():
    """This agent explains the subject; diagnosing the learner is not its job."""
    history = ConceptLearningContext(
        concept_id="binary_search", concept="Binary Search",
        previous_mastery_score=0.3, previous_attempts=2,
        active_misconceptions=["Thinks the list can be unsorted"],
        previous_explanation_strategies=["visual step-by-step"],
        previous_understanding="struggling",
    )
    sent = prompt_from(
        explanation_agent,
        lambda: explanation_agent.create_concept_explanation(
            concept(),
            learner_context=learner_model.build_learner_context("L900"),
            concept_context=history,
        ),
        explanation(),
    )

    assert "Thinks the list can be unsorted" not in sent["prompt"], (
        "a misconception is the Planner's evidence, not this agent's"
    )
    assert "0.3" not in sent["prompt"], "mastery is not this agent's business"
    assert "struggling" not in sent["prompt"]
    assert "read about this concept before" in sent["prompt"]


def test_a_new_concept_claims_no_prior_exposure():
    reset()
    sent = prompt_from(
        explanation_agent,
        lambda: explanation_agent.create_concept_explanation(
            concept(), learner_context=learner_model.build_learner_context("L901")
        ),
        explanation(),
    )
    assert "new to them" in sent["prompt"]
    assert "read about this concept before" not in sent["prompt"]


def test_the_explanation_agent_refuses_another_concepts_evidence():
    wrong = ConceptLearningContext(
        concept_id="heap", concept="Heap",
        previous_mastery_score=0.5, previous_attempts=1,
    )
    rejects(
        lambda: explanation_agent.create_concept_explanation(
            concept("Binary Search"), concept_context=wrong
        ),
        ValueError,
        "must never be used for another",
    )


def test_the_explanation_reaches_the_learning_session():
    reset()
    install_stubs()
    session = start()
    assert session.explanation.title == "Binary Search"
    assert len(session.explanation.how_it_works) >= 3


def test_the_assessment_agent_is_told_which_explanation_was_written():
    """Questions must be answerable from either mode, so it sees both."""
    reset()
    install_stubs()
    start()
    assert captured["assessment_explanation"] is not None

    sent = prompt_from(
        assessment_agent,
        lambda: assessment_agent.create_assessment(
            concept(), plan(), visual(), explanation=explanation()
        ),
        assessment_of(5),
    )
    assert "EITHER the written explanation" in sent["prompt"]


# --------------------------------------------------------------------------
# MCQ generation
# --------------------------------------------------------------------------

def test_at_most_five_questions_survive():
    """The cap is enforced here, not trusted to the model."""
    capped = validate_assessment(assessment_of(8))
    assert len(capped.questions) == MAX_QUESTIONS == 5
    # and the ones kept are the first five, in order
    assert [q.question for q in capped.questions] == [
        f"Question {n}?" for n in range(1, 6)
    ]


def test_a_five_question_set_passes_through_untouched():
    generated = assessment_of(5)
    assert validate_assessment(generated).questions == generated.questions


def test_a_smaller_set_is_allowed_for_a_smaller_concept():
    assert len(validate_assessment(assessment_of(3)).questions) == 3


def test_a_single_question_set_is_rejected():
    """One question scores 0.0 or 1.0 and nothing in between."""
    rejects(lambda: validate_assessment(assessment_of(1)),
            AssessmentInvalid, "at least 2")


def test_every_question_offers_options_and_names_a_key():
    for item in assessment_of(5).questions:
        assert len(item.options) == 4
        assert {option.id for option in item.options} == {"A", "B", "C", "D"}
        assert item.correct_option_id in {o.id for o in item.options}
        assert item.answer_explanation.strip()


def test_a_key_naming_no_option_is_rejected():
    """An unmarkable question would produce invented evidence."""
    broken = Assessment(questions=[
        question("Why?").model_copy(update={"correct_option_id": "D"}).model_copy(
            update={"options": [AnswerOption(id="A", text="one"),
                                AnswerOption(id="B", text="two")]}
        ),
        question("How?"),
    ])
    rejects(lambda: validate_assessment(broken), AssessmentInvalid,
            "it cannot be marked")


def test_duplicate_option_ids_are_rejected():
    doubled = Assessment(questions=[
        question("Why?").model_copy(update={"options": [
            AnswerOption(id="A", text="one"), AnswerOption(id="A", text="two"),
        ]}),
        question("How?"),
    ])
    rejects(lambda: validate_assessment(doubled), AssessmentInvalid,
            "repeats an option id")


def test_a_single_option_question_is_rejected():
    lonely = Assessment(questions=[
        question("Why?").model_copy(
            update={"options": [AnswerOption(id="A", text="one")]}
        ),
        question("How?"),
    ])
    rejects(lambda: validate_assessment(lonely), AssessmentInvalid,
            "between 2 and 4")


def test_blank_text_is_rejected_wherever_it_appears():
    blank_question = Assessment(questions=[
        question("Why?").model_copy(update={"question": "   "}),
        question("How?"),
    ])
    rejects(lambda: validate_assessment(blank_question), AssessmentInvalid,
            "has no text")

    blank_option = Assessment(questions=[
        question("Why?").model_copy(update={"options": [
            AnswerOption(id="A", text="one"), AnswerOption(id="B", text="  "),
        ]}),
        question("How?"),
    ])
    rejects(lambda: validate_assessment(blank_option), AssessmentInvalid,
            "option B has no text")

    blank_why = Assessment(questions=[
        question("Why?").model_copy(update={"answer_explanation": " "}),
        question("How?"),
    ])
    rejects(lambda: validate_assessment(blank_why), AssessmentInvalid,
            "no answer_explanation")


def test_a_blank_misconception_target_is_rejected():
    """Null means 'ordinary question'; an empty string matches nothing."""
    empty = Assessment(questions=[
        question("Why?", target="  "), question("How?"),
    ])
    rejects(lambda: validate_assessment(empty), AssessmentInvalid,
            "blank misconception_target")


def test_the_generation_prompt_asks_for_a_mix_not_definitions():
    sent = prompt_from(
        assessment_agent,
        lambda: assessment_agent.create_assessment(concept(), plan(), visual()),
        assessment_of(5),
    )
    prompt = sent["prompt"]
    assert "Do not make every question a definition question" in prompt
    for kind in ("conceptual", "application", "reasoning", "prediction"):
        assert kind in prompt, kind
    assert "four options with ids A, B, C and D" in prompt
    assert str(MAX_QUESTIONS) in prompt

    instruction = sent["system_instruction"]
    assert "distractors" in instruction
    assert "obvious filler" in instruction


# --------------------------------------------------------------------------
# the answer key never reaches the browser
# --------------------------------------------------------------------------

def test_the_learner_view_drops_the_key():
    view = assessment_of(3).for_learner("handle")
    serialized = view.model_dump_json()

    assert "correct_option_id" not in serialized
    assert "answer_explanation" not in serialized
    assert "misconception_target" not in serialized
    # but the learner still gets what they need to answer
    assert len(view.questions) == 3
    assert len(view.questions[0].options) == 4


def test_the_learner_view_drops_the_misconception_target():
    view = assessment_of(2, targets={1: "Thinks it works unsorted"}).for_learner(
        "handle"
    )
    assert "Thinks it works unsorted" not in view.model_dump_json()


def test_the_whole_session_sent_to_the_browser_carries_no_key():
    """The end-to-end guarantee, checked on the payload itself."""
    reset()
    install_stubs()
    captured["stub_assessment"] = assessment_of(
        5, targets={2: "Thinks it works unsorted"}
    )
    session = start()

    payload = session.model_dump_json()
    assert "correct_option_id" not in payload
    assert "answer_explanation" not in payload
    assert "Because the range halves at every comparison." not in payload
    assert "Thinks it works unsorted" not in payload


def test_questions_are_numbered_from_one_in_order():
    view = assessment_of(5).for_learner("handle")
    assert [q.number for q in view.questions] == [1, 2, 3, 4, 5]


def test_the_handle_reveals_nothing_about_the_assessment():
    reset()
    install_stubs()
    session = start()
    handle = session.assessment.assessment_id
    assert handle
    assert "binary" not in handle.lower()
    assert "L001" not in handle


# --------------------------------------------------------------------------
# the assessment store
# --------------------------------------------------------------------------

def test_the_key_is_retrievable_server_side_only():
    assessment_store.reset()
    generated = assessment_of(3)
    handle = assessment_store.store_assessment("L001", "binary_search", generated)

    stored = assessment_store.get_assessment("L001", "binary_search", handle)
    assert stored.questions[0].correct_option_id == "A"


def test_an_unknown_handle_is_refused():
    assessment_store.reset()
    rejects(lambda: assessment_store.get_assessment("L001", "binary_search", "no"),
            UnknownAssessment, "no longer available")


def test_another_learners_handle_is_refused():
    assessment_store.reset()
    handle = assessment_store.store_assessment(
        "L001", "binary_search", assessment_of(3)
    )
    rejects(lambda: assessment_store.get_assessment("L002", "binary_search", handle),
            UnknownAssessment, "no longer available")


def test_another_concepts_handle_is_refused():
    assessment_store.reset()
    handle = assessment_store.store_assessment(
        "L001", "binary_search", assessment_of(3)
    )
    rejects(lambda: assessment_store.get_assessment("L001", "heap", handle),
            UnknownAssessment, "no longer available")


def test_somebody_elses_handle_is_indistinguishable_from_a_made_up_one():
    """Ownership is now a security boundary, so it must not be an oracle.

    This assertion is stronger than the one it replaces. Until
    authentication existed, a mismatched handle was a wiring mistake and
    saying so plainly helped whoever had mis-wired it. Identity now comes
    from a verified token, so the same message would tell somebody
    holding a stolen handle whether it is real — the difference between
    "that assessment is not yours" and "there is no such assessment" is
    exactly what a probe is looking for.
    """
    assessment_store.reset()
    handle = assessment_store.store_assessment(
        "L001", "binary_search", assessment_of(3)
    )

    def refusal(call):
        try:
            call()
        except UnknownAssessment as exc:
            return str(exc)
        raise AssertionError("expected a refusal")

    invented = refusal(
        lambda: assessment_store.get_assessment("L002", "binary_search", "made-up")
    )
    borrowed = refusal(
        lambda: assessment_store.get_assessment("L002", "binary_search", handle)
    )
    wrong_concept = refusal(
        lambda: assessment_store.get_assessment("L001", "heap", handle)
    )

    assert invented == borrowed == wrong_concept, (
        invented, borrowed, wrong_concept
    )


# --------------------------------------------------------------------------
# marking a whole sitting
# --------------------------------------------------------------------------

def test_score_is_the_proportion_answered_correctly():
    generated = assessment_of(5)
    review = mark(generated, {1: "A", 2: "A", 3: "A", 4: "A", 5: "B"})
    assert review.correct_count == 4
    assert review.total_questions == 5
    assert review.score == 0.8


def test_a_perfect_and_an_empty_sitting_both_score_correctly():
    generated = assessment_of(4)
    assert mark(generated, {n: "A" for n in range(1, 5)}).score == 1.0
    assert mark(generated, {n: "B" for n in range(1, 5)}).score == 0.0


def test_unanswered_questions_count_against_the_score():
    """Skipping must not be a way to raise the proportion correct."""
    generated = assessment_of(5)
    review = mark(generated, {1: "A", 2: "A"})
    assert review.total_questions == 5, "the denominator is the whole set"
    assert review.correct_count == 2
    assert review.score == 0.4

    skipped = [o for o in review.outcomes if o.selected_option_id is None]
    assert len(skipped) == 3
    assert all(not o.is_correct for o in skipped)


def test_an_explicitly_null_answer_is_the_same_as_a_missing_one():
    generated = assessment_of(3)
    explicit = mark(generated, {1: "A", 2: None, 3: None})
    implicit = mark(generated, {1: "A"})
    assert explicit.model_dump() == implicit.model_dump()


def test_an_empty_submission_is_handled_rather_than_crashing():
    generated = assessment_of(3)
    review = grade_submission(
        generated, AssessmentSubmission(assessment_id="t", answers=[])
    )
    assert review.score == 0.0
    assert review.correct_count == 0
    assert len(review.outcomes) == 3


def test_a_duplicated_answer_is_rejected():
    generated = assessment_of(3)
    rejects(
        lambda: grade_submission(generated, AssessmentSubmission(
            assessment_id="t",
            answers=[SubmittedAnswer(number=1, selected_option_id="A"),
                     SubmittedAnswer(number=1, selected_option_id="B")],
        )),
        AssessmentSubmissionInvalid, "answered twice",
    )


def test_an_answer_to_a_question_that_does_not_exist_is_rejected():
    generated = assessment_of(3)
    rejects(lambda: mark(generated, {9: "A"}),
            AssessmentSubmissionInvalid, "has 3 questions")


def test_the_review_shows_what_was_picked_and_what_was_right():
    """§12 — enough for a question-level review the learner can read."""
    generated = assessment_of(3)
    review = mark(generated, {1: "A", 2: "C"})

    first, second, third = review.outcomes
    assert first.is_correct and first.selected_option_id == "A"
    assert not second.is_correct and second.selected_option_id == "C"
    assert second.correct_option_id == "A"
    assert second.answer_explanation
    assert third.selected_option_id is None
    assert [o.number for o in review.outcomes] == [1, 2, 3]
    assert len(review.incorrect()) == 2


def test_marking_is_arithmetic_and_not_a_model_call():
    """The model is never given the chance to miscount."""
    reset()
    install_stubs()
    captured["stub_assessment"] = assessment_of(5)
    session = start()

    # the grading stub returns a fixed judgement whatever the marking says
    captured["stub_result"] = result(score=0.0, understanding="struggling")
    outcome = answer_all("L001", session, {1: "A", 2: "A", 3: "A", 4: "B", 5: "B"})

    assert outcome.review.correct_count == 3
    assert outcome.review.score == 0.6
    # and the grader was handed that marking rather than asked to do it
    assert captured["evaluate_review"].score == 0.6


def test_the_grader_is_handed_the_review_not_the_answer_key():
    reset()
    install_stubs()
    captured["stub_assessment"] = assessment_of(
        3, targets={1: "Thinks it works unsorted"}
    )
    session = start()
    answer_all("L001", session)

    handed = captured["evaluate_review"].model_dump_json()
    assert "misconception_target" not in handed
    assert "Thinks it works unsorted" not in handed


# --------------------------------------------------------------------------
# one submission is one attempt
# --------------------------------------------------------------------------

def test_five_questions_record_a_single_attempt():
    """§10/§14 — the length of the question set must not drive mastery."""
    reset()
    install_stubs()
    captured["stub_assessment"] = assessment_of(5)
    session = start()
    captured["stub_result"] = result(0.8, "mastered")
    captured["stub_decision"] = decision(action="increase_difficulty")

    outcome = answer_all("L001", session)

    progress = outcome.learner.concept_progress["binary_search"]
    assert progress.attempts == 1, "five answers are one attempt"
    assert len(outcome.learner.learning_history) == 1
    assert progress.mastery_score == 0.8


def test_mastery_moves_once_per_assessment_not_once_per_question():
    reset()
    install_stubs()
    captured["stub_assessment"] = assessment_of(5)

    session = start()
    captured["stub_result"] = result(0.4, "partial")
    answer_all("L001", session)

    session = start()
    captured["stub_result"] = result(0.9, "mastered")
    captured["stub_decision"] = decision(action="increase_difficulty")
    outcome = answer_all("L001", session)

    progress = outcome.learner.concept_progress["binary_search"]
    assert progress.attempts == 2
    # one blend, not five: 0.6*0.9 + 0.4*0.4
    assert progress.mastery_score == 0.7
    assert [h.mastery_after_attempt for h in outcome.learner.learning_history] == [
        0.4, 0.7
    ]


def test_two_concepts_stay_independent_across_assessments():
    reset()
    install_stubs("Binary Search")
    captured["stub_result"] = result(0.3, "struggling")
    answer_all("L001", start())

    install_stubs("Heap")
    captured["stub_result"] = result(0.9, "mastered")
    captured["stub_decision"] = decision(action="move_to_next")
    outcome = answer_all("L001", start())

    assert set(outcome.learner.concept_progress) == {"binary_search", "heap"}
    assert outcome.learner.concept_progress["binary_search"].mastery_score == 0.3
    assert outcome.learner.concept_progress["heap"].mastery_score == 0.9


def test_history_from_an_earlier_sitting_is_still_offered_to_the_next():
    reset()
    install_stubs()
    captured["stub_result"] = result(0.3, "struggling")
    answer_all("L001", start())

    session = start()
    assert session.concept_context is not None
    assert session.concept_context.previous_attempts == 1
    assert session.concept_context.previous_mastery_score == 0.3
    assert captured["explain_concept_context"] is not None


# --------------------------------------------------------------------------
# misconceptions across a whole sitting
# --------------------------------------------------------------------------

UNSORTED = "Thinks binary search works on unsorted data"


def test_wrong_answers_can_produce_a_misconception():
    reset()
    install_stubs()
    captured["stub_assessment"] = assessment_of(5)
    session = start()
    captured["stub_result"] = result(0.4, "partial", [UNSORTED])

    outcome = answer_all("L001", session, {1: "A", 2: "A", 3: "B", 4: "B", 5: "B"})

    records = outcome.learner.concept_progress["binary_search"].misconceptions
    assert [r.misconception for r in records] == [UNSORTED]
    assert records[0].status == "active"


def test_an_answered_target_can_resolve_a_misconception():
    reset()
    install_stubs()
    captured["stub_assessment"] = assessment_of(3)
    session = start()
    captured["stub_result"] = result(0.4, "partial", [UNSORTED])
    answer_all("L001", session, {1: "B", 2: "B", 3: "B"})

    # a later sitting deliberately probes it, and finds nothing
    install_stubs()
    captured["stub_assessment"] = assessment_of(3, targets={2: UNSORTED})
    session = start()
    captured["stub_result"] = result(0.9, "mastered")
    captured["stub_decision"] = decision(action="increase_difficulty")
    outcome = answer_all("L001", session)

    records = outcome.learner.concept_progress["binary_search"].misconceptions
    assert records[0].status == "resolved"
    assert records[0].last_checked_attempt == 2


def test_a_skipped_target_question_checks_nothing():
    """Ignoring the question about it must not clear a misconception."""
    reset()
    install_stubs()
    captured["stub_assessment"] = assessment_of(3)
    session = start()
    captured["stub_result"] = result(0.4, "partial", [UNSORTED])
    answer_all("L001", session, {1: "B", 2: "B", 3: "B"})

    install_stubs()
    captured["stub_assessment"] = assessment_of(3, targets={2: UNSORTED})
    session = start()
    captured["stub_result"] = result(0.9, "mastered")
    captured["stub_decision"] = decision(action="increase_difficulty")
    # question 2 is the probe, and it is left blank
    outcome = answer_all("L001", session, {1: "A", 3: "A"})

    records = outcome.learner.concept_progress["binary_search"].misconceptions
    assert records[0].status == "active", (
        "a question the learner skipped is evidence of nothing"
    )
    assert records[0].last_checked_attempt is None


def test_several_targets_in_one_sitting_are_settled_separately():
    reset()
    install_stubs()
    other = "Confuses the midpoint with the median"
    captured["stub_assessment"] = assessment_of(3)
    session = start()
    captured["stub_result"] = result(0.2, "struggling", [UNSORTED, other])
    answer_all("L001", session, {1: "B", 2: "B", 3: "B"})

    install_stubs()
    captured["stub_assessment"] = assessment_of(
        4, targets={1: UNSORTED, 2: other}
    )
    session = start()
    # the learner still shows one of the two
    captured["stub_result"] = result(0.5, "partial", [other])
    outcome = answer_all("L001", session)

    by_text = {
        r.misconception: r
        for r in outcome.learner.concept_progress["binary_search"].misconceptions
    }
    assert by_text[UNSORTED].status == "resolved"
    assert by_text[other].status == "active"


def test_the_misconception_target_never_reaches_the_outcome():
    """It is internal bookkeeping, and the outcome is rendered to a learner."""
    reset()
    install_stubs()
    captured["stub_assessment"] = assessment_of(3, targets={1: UNSORTED})
    session = start()
    captured["stub_result"] = result(0.6, "partial")
    outcome = answer_all("L001", session)

    rendered = json.loads(outcome.model_dump_json())
    assert "misconception_target" not in json.dumps(rendered["review"])
    assert UNSORTED not in json.dumps(rendered["review"])


# --------------------------------------------------------------------------
# adaptation reads the whole assessment
# --------------------------------------------------------------------------

def adapt(graded, chosen):
    """Run the real adaptation agent, with the model's answer fixed."""
    return prompt_from(
        adaptation_agent,
        lambda: adaptation_agent.decide_adaptation(
            concept(), plan(), visual(), graded
        ),
        chosen,
    )


def test_a_struggling_assessment_cannot_advance_the_learner():
    """The existing guard still holds now the grade comes from five answers."""
    for action in ("move_to_next", "increase_difficulty"):
        rejects(
            lambda a=action: adapt(
                result(0.2, "struggling"), decision(action=a)
            ),
            ValueError,
            "cannot be advanced or given harder material",
        )


def test_a_mastered_assessment_can_raise_the_difficulty():
    sent = adapt(
        result(1.0, "mastered"),
        decision(action="increase_difficulty", difficulty="intermediate"),
    )
    assert "Score on this answer: 1.0" in sent["prompt"]


def test_a_partial_assessment_can_be_re_explained():
    """Partial leaves the choice open; targeted re-teaching is allowed."""
    sent = adapt(
        result(0.6, "partial", [UNSORTED]),
        decision(action="re_explain", style="contrast-driven", target=UNSORTED),
    )
    assert UNSORTED in sent["prompt"]


def test_the_decision_is_made_from_the_current_sitting():
    reset()
    install_stubs()
    captured["stub_assessment"] = assessment_of(5)
    session = start()
    captured["stub_result"] = result(0.8, "mastered")
    captured["stub_decision"] = decision(action="increase_difficulty")
    answer_all("L001", session)

    assert captured["adapt_result"].score == 0.8
    assert captured["adapt_result"].understanding == "mastered"


def test_re_explaining_produces_a_new_visual_for_the_same_component():
    """§15 — one animation component, whatever produced the explanation."""
    reset()
    install_stubs()
    session = start()
    captured["stub_result"] = result(0.2, "struggling", [UNSORTED])
    captured["stub_decision"] = decision(
        action="re_explain", style="analogy-based", target=UNSORTED
    )
    outcome = answer_all("L001", session)

    assert outcome.next_visual_explanation is not None
    assert outcome.next_visual_explanation.visual_type == "array"
    assert outcome.next_visual_explanation.title != session.visual_explanation.title


# --------------------------------------------------------------------------
# the visual contract is unchanged and still generically renderable
# --------------------------------------------------------------------------

VALID_STATES = {"default", "highlighted", "eliminated", "found"}


def animated():
    """A multi-frame visual of the kind the agent produces."""
    return VisualExplanation(
        visual_type="array",
        title="Binary Search over a sorted array",
        description="Halving the range.",
        steps=[
            VisualStep(step=1, explanation="The whole range is in play.",
                       elements=[VisualElement(value=v, state="default")
                                 for v in ("2", "4", "7", "9")]),
            VisualStep(step=2, explanation="We check the middle value.",
                       elements=[VisualElement(value="2", state="default"),
                                 VisualElement(value="4", state="highlighted"),
                                 VisualElement(value="7", state="default"),
                                 VisualElement(value="9", state="default")]),
            VisualStep(step=3, explanation="The left half is ruled out.",
                       elements=[VisualElement(value="2", state="eliminated"),
                                 VisualElement(value="4", state="eliminated"),
                                 VisualElement(value="7", state="found"),
                                 VisualElement(value="9", state="default")]),
        ],
    )


def test_the_visual_contract_is_unchanged():
    """The animation is a frontend change; the data shape it reads is not."""
    assert set(VisualExplanation.model_fields) == {
        "visual_type", "title", "description", "steps"
    }
    assert set(VisualStep.model_fields) == {"step", "elements", "explanation"}
    assert set(VisualElement.model_fields) == {"value", "state"}


def test_frames_keep_their_order_and_numbering():
    frames = animated().steps
    assert [f.step for f in frames] == [1, 2, 3]
    assert [f.step for f in frames] == sorted(f.step for f in frames)


def test_only_the_four_renderable_states_are_valid():
    for frame in animated().steps:
        for element in frame.elements:
            assert element.state in VALID_STATES


def test_every_frame_carries_the_whole_picture_and_its_narration():
    """What makes generic animation possible: no frame needs the last one."""
    frames = animated().steps
    widths = {len(frame.elements) for frame in frames}
    assert len(widths) == 1, "element count must not change between frames"
    for frame in frames:
        assert frame.explanation.strip(), "each frame narrates itself"
        assert frame.elements


def test_the_narration_comes_from_the_agent_not_the_frontend():
    """§6 — the wording is the model's, so the view must not author any."""
    source = (
        REPO / "frontend" / "src" / "components" / "VisualExplanationView.tsx"
    ).read_text(encoding="utf-8")

    # no concept is named in the component that draws every concept
    for term in ("binary search", "binarysearch", "midpoint", "sorted array",
                 "recursion", "heap", "pivot"):
        assert term not in source.lower(), (
            f"{term!r} is hard-coded into the animation component"
        )

    # and the caption shown is the step's own text
    assert "frame.explanation" in source


def test_the_animation_component_is_reused_for_every_explanation():
    """§15 — one component for the first, the re-teach and the harder one.

    Counted across the whole frontend rather than inside App.tsx, which
    is where both call sites used to live. The adapted lesson now has a
    component of its own because it has three states to tell apart, and
    the property being protected was never "two tags in one file" — it
    is that there is exactly one animation component and no forked
    variant for the harder or the re-taught explanation.
    """
    frontend = REPO / "frontend" / "src"
    uses = 0
    for path in frontend.rglob("*.tsx"):
        text = path.read_text(encoding="utf-8")
        uses += text.count("<VisualExplanationView")
        assert "VisualExplanationView2" not in text, path.name
        assert "HarderVisualExplanationView" not in text, path.name
    assert uses >= 2, f"the animation component is used {uses} time(s)"


if __name__ == "__main__":
    # Close the route to the live API before a single test runs.
    from no_database import install as close_database
    from no_gemini import install as close_gemini

    close_gemini()
    close_database()

    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failures = 0
    for test in tests:
        try:
            test()
        except AssertionError as exc:
            failures += 1
            print(f"[FAIL] {test.__name__}\n       {exc}")
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"[ERROR] {test.__name__}\n        {type(exc).__name__}: {exc}")
        else:
            print(f"[PASS] {test.__name__}")
    print(f"\n{len(tests) - failures}/{len(tests)} passed")
    sys.exit(1 if failures else 0)
