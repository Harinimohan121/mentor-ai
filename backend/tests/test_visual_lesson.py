"""Tests for the VisualLesson contract and its projection to frames.

The rules under test:

  - a lesson describes what things ARE, never where they are
  - an id names one thing for the whole lesson, and recurs across scenes
  - references resolve, nothing is blank, and nothing is repaired
  - projecting to the old frame contract is deterministic and pure
  - the frontend's contract is untouched by any of it

No Gemini calls. The model is stubbed wherever an agent is exercised.

Run:  .venv/Scripts/python.exe tests/test_visual_lesson.py
"""

import ast
import os
import pathlib
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from typing import get_args

from app.agents import visual_explanation as visual_agent
from app.models.learning import (
    AdaptationDecision,
    AnswerOption,
    Assessment,
    AssessmentQuestion,
    AssessmentResult,
    AssessmentSubmission,
    ConceptAnalysis,
    ConceptExplanation,
    ElementKind,
    LearningPlan,
    LessonElement,
    LessonScene,
    PROJECTED_STATE,
    SubmittedAnswer,
    VisualElement,
    VisualExplanation,
    VisualLesson,
    VisualLessonInvalid,
    VisualState,
    VisualStep,
    validate_visual_lesson,
)
from app.models.video import LessonVideo
from app.orchestration import orchestrator
from app.services import assessment_store
from app.services.learner_model import reset

BACKEND = pathlib.Path(__file__).resolve().parents[1]

captured: dict = {}


# --------------------------------------------------------------------------
# fixtures
# --------------------------------------------------------------------------

def concept(name="Binary Search"):
    return ConceptAnalysis(
        concept=name, difficulty="beginner", prerequisites=["Arrays"],
        subtopics=["Halving the range"],
        learning_objective=f"Understand {name}.",
    )


def plan(style="example-driven"):
    return LearningPlan(
        steps=["step one", "step two"], explanation_style=style,
        estimated_steps=2,
    )


def element(id="cell_1", kind="array", value="42", state="default",
            parent_id=None, target_id=None):
    return LessonElement(
        id=id, kind=kind, value=value, state=state,
        parent_id=parent_id, target_id=target_id,
    )


def scene(scene_id="setup", purpose="setup", elements=None,
          caption="A caption.", narration="A narration sentence.",
          emphasis="normal"):
    return LessonScene(
        scene_id=scene_id, purpose=purpose,
        elements=list(elements) if elements is not None else [element()],
        caption=caption, narration=narration, emphasis=emphasis,
    )


def lesson(title="A visual lesson", introduction="What you are about to see.",
           scenes=None):
    return VisualLesson(
        title=title, introduction=introduction,
        scenes=list(scenes) if scenes is not None else [
            scene(scene_id="one"), scene(scene_id="two", purpose="step"),
        ],
    )


def explanation():
    return ConceptExplanation(
        title="Binary Search",
        overview="A long enough overview to clear the validation floor here.",
        why_it_matters="Checking every element in turn is slow on large input.",
        key_idea="Comparing the middle element rules out one whole half.",
        how_it_works=["Look at the middle.", "Compare it.", "Repeat."],
        example="Searching for 7 in 2, 4, 7, 9 lands on 7 after two looks.",
        important_points=["It must be sorted.", "Halving gives log n."],
    )


def question(text="Why?"):
    return AssessmentQuestion(
        question=text,
        options=[
            AnswerOption(id="A", text="right"),
            AnswerOption(id="B", text="wrong"),
        ],
        correct_option_id="A", answer_explanation="Because.",
        type="conceptual", difficulty="beginner",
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


def rejects(call, exception, fragment):
    """Assert `call` is refused by `exception`, for the stated reason."""
    try:
        call()
    except exception as exc:
        assert fragment in str(exc), (fragment, str(exc))
    else:
        raise AssertionError(f"expected rejection: {fragment}")


def prompt_from(module, call, value):
    """Run `call` with the model stubbed out, and return what was sent."""
    sent = {}

    def _capture(prompt, schema, system_instruction=None):
        sent["prompt"] = prompt
        sent["schema"] = schema
        sent["system_instruction"] = system_instruction
        return value

    original = module.generate_structured
    module.generate_structured = _capture
    try:
        sent["returned"] = call()
    finally:
        module.generate_structured = original
    return sent


def install_stubs(concept_name="Binary Search"):
    """Swap every agent the orchestrator calls for a recording stub."""
    captured.clear()
    assessment_store.reset()

    def _analyze(prompt):
        return concept(concept_name)

    def _explain(c, learner_context=None, concept_context=None):
        return explanation()

    def _plan(c, learner_context=None, concept_context=None,
              raise_difficulty_to=None, reteach_misconception=None,
              avoid_explanation_style=None):
        return plan()

    def _lesson(c, p, explanation_style=None, target_misconception=None,
                difficulty=None, adaptation_action=None):
        captured["lesson_calls"] = captured.get("lesson_calls", 0) + 1
        captured["lesson_action"] = adaptation_action
        return lesson(title=f"lesson for {adaptation_action}")

    def _assessment(c, p, v, explanation=None, concept_context=None):
        captured["assessment_visual"] = v
        return Assessment(questions=[question(), question("How?")])

    def _evaluate(c, review):
        return captured.get("stub_result", result())

    def _adapt(c, p, v, r, concept_context=None):
        captured["adapt_visual"] = v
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
    orchestrator.create_visual_lesson = _lesson
    orchestrator.create_assessment = _assessment
    orchestrator.evaluate_assessment = _evaluate
    orchestrator.decide_adaptation = _adapt


def answer_all(learner_id, session):
    return orchestrator.process_assessment_submission(
        learner_id, session.concept, session.plan, session.visual_explanation,
        AssessmentSubmission(
            assessment_id=session.assessment.assessment_id,
            answers=[
                SubmittedAnswer(number=q.number, selected_option_id="A")
                for q in session.assessment.questions
            ],
        ),
    )


# --------------------------------------------------------------------------
# model construction
# --------------------------------------------------------------------------

def test_every_element_kind_can_be_constructed():
    kinds = get_args(ElementKind)
    assert set(kinds) == {
        "array", "text", "pointer", "label", "group", "arrow", "code",
        "stack", "node",
    }
    for kind in kinds:
        built = element(id=f"e_{kind}", kind=kind, value="v")
        assert built.kind == kind


def test_every_visual_state_can_be_constructed():
    states = get_args(VisualState)
    assert set(states) == {"default", "highlighted", "active", "muted"}
    for state in states:
        assert element(state=state).state == state


def test_the_lesson_vocabulary_has_no_search_specific_states():
    """'eliminated' and 'found' describe a search, not a visualization."""
    states = set(get_args(VisualState))
    assert "eliminated" not in states
    assert "found" not in states


def test_element_defaults_are_sensible():
    bare = LessonElement(id="e1", kind="text", value="hello")
    assert bare.state == "default"
    assert bare.parent_id is None
    assert bare.target_id is None


def test_a_valid_element_scene_and_lesson_construct():
    built = lesson()
    assert isinstance(built, VisualLesson)
    assert len(built.scenes) == 2
    assert isinstance(built.scenes[0], LessonScene)
    assert isinstance(built.scenes[0].elements[0], LessonElement)


def test_scene_emphasis_defaults_to_normal():
    assert scene().emphasis == "normal"
    assert scene(emphasis="key").emphasis == "key"


def test_the_lesson_carries_no_geometry_or_timing():
    """The contract's whole point: nothing here is a renderer decision."""
    forbidden = {
        "x", "y", "width", "height", "font", "font_size", "color", "colour",
        "z_index", "duration", "start_time", "end_time", "seconds",
        "milliseconds", "frame_rate", "resolution", "codec", "bitrate",
        "file_path", "video_url", "audio_url", "transitions",
    }
    for model in (LessonElement, LessonScene, VisualLesson):
        leaked = forbidden & set(model.model_fields)
        assert not leaked, f"{model.__name__} leaks renderer fields: {leaked}"


# --------------------------------------------------------------------------
# validation
# --------------------------------------------------------------------------

def test_a_valid_lesson_passes_through_unchanged():
    built = lesson()
    assert validate_visual_lesson(built) is built


def test_a_blank_title_is_rejected():
    rejects(lambda: validate_visual_lesson(lesson(title="   ")),
            VisualLessonInvalid, "title must not be empty")


def test_a_blank_introduction_is_rejected():
    rejects(lambda: validate_visual_lesson(lesson(introduction=" ")),
            VisualLessonInvalid, "introduction must not be empty")


def test_fewer_than_two_scenes_is_rejected():
    rejects(lambda: validate_visual_lesson(lesson(scenes=[scene()])),
            VisualLessonInvalid, "at least 2")
    rejects(lambda: validate_visual_lesson(lesson(scenes=[])),
            VisualLessonInvalid, "at least 2")


def test_duplicate_scene_ids_are_rejected():
    rejects(
        lambda: validate_visual_lesson(lesson(scenes=[
            scene(scene_id="same"), scene(scene_id="same"),
        ])),
        VisualLessonInvalid, "repeats scene_id",
    )


def test_a_blank_scene_id_is_rejected():
    rejects(
        lambda: validate_visual_lesson(lesson(scenes=[
            scene(scene_id="  "), scene(scene_id="two"),
        ])),
        VisualLessonInvalid, "blank scene_id",
    )


def test_a_blank_caption_is_rejected():
    rejects(
        lambda: validate_visual_lesson(lesson(scenes=[
            scene(scene_id="one", caption="   "), scene(scene_id="two"),
        ])),
        VisualLessonInvalid, "blank caption",
    )


def test_a_blank_narration_is_rejected():
    rejects(
        lambda: validate_visual_lesson(lesson(scenes=[
            scene(scene_id="one", narration=""), scene(scene_id="two"),
        ])),
        VisualLessonInvalid, "blank narration",
    )


def test_a_scene_with_no_elements_is_rejected():
    rejects(
        lambda: validate_visual_lesson(lesson(scenes=[
            scene(scene_id="one", elements=[]), scene(scene_id="two"),
        ])),
        VisualLessonInvalid, "has no elements",
    )


def test_a_blank_element_id_is_rejected():
    rejects(
        lambda: validate_visual_lesson(lesson(scenes=[
            scene(scene_id="one", elements=[element(id="  ")]),
            scene(scene_id="two"),
        ])),
        VisualLessonInvalid, "blank id",
    )


def test_a_blank_element_value_is_rejected():
    rejects(
        lambda: validate_visual_lesson(lesson(scenes=[
            scene(scene_id="one", elements=[element(value=" ")]),
            scene(scene_id="two"),
        ])),
        VisualLessonInvalid, "blank value",
    )


def test_an_unresolvable_parent_id_is_rejected():
    rejects(
        lambda: validate_visual_lesson(lesson(scenes=[
            scene(scene_id="one", elements=[
                element(id="child", parent_id="nowhere"),
            ]),
            scene(scene_id="two"),
        ])),
        VisualLessonInvalid, "parent_id 'nowhere'",
    )


def test_an_unresolvable_target_id_is_rejected():
    rejects(
        lambda: validate_visual_lesson(lesson(scenes=[
            scene(scene_id="one", elements=[
                element(id="ptr", kind="pointer", target_id="nowhere"),
            ]),
            scene(scene_id="two"),
        ])),
        VisualLessonInvalid, "target_id 'nowhere'",
    )


def test_a_reference_into_another_scene_is_rejected():
    """A pointer can only aim at something on screen beside it."""
    rejects(
        lambda: validate_visual_lesson(lesson(scenes=[
            scene(scene_id="one", elements=[element(id="cell_1")]),
            scene(scene_id="two", elements=[
                element(id="ptr", kind="pointer", target_id="only_in_one"),
                element(id="only_in_one", value="x"),
            ][:1]),
        ])),
        VisualLessonInvalid, "target_id 'only_in_one'",
    )


def test_valid_parent_and_target_references_are_accepted():
    built = lesson(scenes=[
        scene(scene_id="one", elements=[
            element(id="box", kind="group", value="the group"),
            element(id="cell_1", parent_id="box"),
            element(id="ptr", kind="pointer", value="mid", target_id="cell_1"),
        ]),
        scene(scene_id="two", elements=[
            element(id="box", kind="group", value="the group"),
            element(id="cell_1", parent_id="box", state="highlighted"),
            element(id="ptr", kind="pointer", value="mid", target_id="cell_1"),
        ]),
    ])
    assert validate_visual_lesson(built) is built


def test_a_forward_reference_within_a_scene_is_accepted():
    """Declaration order inside a scene must not matter."""
    built = lesson(scenes=[
        scene(scene_id="one", elements=[
            element(id="ptr", kind="pointer", value="mid", target_id="cell_1"),
            element(id="cell_1"),
        ]),
        scene(scene_id="two"),
    ])
    assert validate_visual_lesson(built) is built


def test_an_element_cannot_be_its_own_parent():
    rejects(
        lambda: validate_visual_lesson(lesson(scenes=[
            scene(scene_id="one", elements=[
                element(id="loop", kind="group", parent_id="loop"),
            ]),
            scene(scene_id="two"),
        ])),
        VisualLessonInvalid, "is its own parent",
    )


def test_validation_imposes_no_pedagogical_rules():
    """Concept-independent: no state ordering, no purpose ordering.

    A rule like 'nothing is found before something is highlighted' is
    true of a search and meaningless for a stack or a class diagram, so
    none is enforced.
    """
    upside_down = lesson(scenes=[
        scene(scene_id="one", purpose="recap",
              elements=[element(state="muted")]),
        scene(scene_id="two", purpose="setup",
              elements=[element(state="active")]),
        scene(scene_id="three", purpose="contrast",
              elements=[element(state="highlighted")]),
    ])
    assert validate_visual_lesson(upside_down) is upside_down


def test_validation_does_not_repair():
    """The project convention: raise, never quietly fix."""
    broken = lesson(scenes=[
        scene(scene_id="one", elements=[element(id="  ")]),
        scene(scene_id="two"),
    ])
    before = broken.model_dump()
    try:
        validate_visual_lesson(broken)
    except VisualLessonInvalid:
        pass
    assert broken.model_dump() == before, "validation must not mutate"


# --------------------------------------------------------------------------
# element identity across scenes
# --------------------------------------------------------------------------

def test_the_same_id_may_appear_in_every_scene():
    """The central identity rule: recurrence is the point, not an error."""
    built = lesson(scenes=[
        scene(scene_id="s1", elements=[
            element(id="array_1", value="4"), element(id="array_2", value="8"),
        ]),
        scene(scene_id="s2", elements=[
            element(id="array_1", value="4", state="highlighted"),
            element(id="array_2", value="8"),
        ]),
        scene(scene_id="s3", elements=[
            element(id="array_1", value="4", state="muted"),
            element(id="array_2", value="8", state="active"),
        ]),
    ])
    assert validate_visual_lesson(built) is built


def test_the_same_id_may_change_state_and_value_across_scenes():
    """A counter that ticks is still the same counter."""
    built = lesson(scenes=[
        scene(scene_id="s1", elements=[
            element(id="counter", kind="text", value="0"),
        ]),
        scene(scene_id="s2", elements=[
            element(id="counter", kind="text", value="1", state="highlighted"),
        ]),
    ])
    assert validate_visual_lesson(built) is built


def test_one_id_used_for_two_different_things_is_rejected():
    """Uniqueness is of identity: an id names one thing in the lesson."""
    rejects(
        lambda: validate_visual_lesson(lesson(scenes=[
            scene(scene_id="s1", elements=[
                element(id="mid", kind="pointer", value="mid"),
            ]),
            scene(scene_id="s2", elements=[
                element(id="mid", kind="code", value="mid = (lo+hi)//2"),
            ]),
        ])),
        VisualLessonInvalid, "one id must name one thing",
    )


def test_a_repeated_id_within_one_scene_is_rejected():
    rejects(
        lambda: validate_visual_lesson(lesson(scenes=[
            scene(scene_id="s1", elements=[
                element(id="cell_1", value="4"),
                element(id="cell_1", value="8"),
            ]),
            scene(scene_id="s2"),
        ])),
        VisualLessonInvalid, "repeats id 'cell_1' within the same scene",
    )


# --------------------------------------------------------------------------
# projection to the frame contract the frontend renders
# --------------------------------------------------------------------------

def array_lesson():
    """Three scenes over the same four cells, exercising every state."""
    def cells(states):
        return [
            element(id=f"array_{n}", value=str(value), state=state)
            for n, (value, state) in enumerate(zip((2, 4, 7, 9), states), 1)
        ]

    return lesson(
        title="Halving the range",
        introduction="Watch the range shrink.",
        scenes=[
            scene(scene_id="s1", purpose="setup",
                  elements=cells(("default",) * 4),
                  caption="The whole range.", narration="Everything is in play."),
            scene(scene_id="s2", purpose="step",
                  elements=cells(("default", "highlighted", "default", "default")),
                  caption="Check the middle.", narration="We compare the middle."),
            scene(scene_id="s3", purpose="result",
                  elements=cells(("muted", "muted", "active", "default")),
                  caption="The left is out.", narration="That half is set aside."),
        ],
    )


def test_projection_returns_the_exact_old_contract():
    frames = array_lesson().for_frames()
    assert isinstance(frames, VisualExplanation)
    assert set(VisualExplanation.model_fields) == {
        "visual_type", "title", "description", "steps"
    }
    assert set(VisualStep.model_fields) == {"step", "elements", "explanation"}
    assert set(VisualElement.model_fields) == {"value", "state"}


def test_projection_keeps_visual_type_array():
    assert array_lesson().for_frames().visual_type == "array"


def test_projection_carries_title_and_introduction():
    frames = array_lesson().for_frames()
    assert frames.title == "Halving the range"
    assert frames.description == "Watch the range shrink."


def test_one_scene_becomes_one_frame_in_order():
    frames = array_lesson().for_frames()
    assert len(frames.steps) == 3
    assert [f.step for f in frames.steps] == [1, 2, 3]


def test_step_numbering_restarts_at_one_regardless_of_scene_ids():
    frames = lesson(scenes=[
        scene(scene_id="zzz_last"), scene(scene_id="aaa_first"),
        scene(scene_id="mmm_middle"),
    ]).for_frames()
    assert [f.step for f in frames.steps] == [1, 2, 3]


def test_array_element_order_is_preserved():
    frames = array_lesson().for_frames()
    for frame in frames.steps:
        assert [e.value for e in frame.elements] == ["2", "4", "7", "9"]


def test_state_mapping_is_exactly_as_specified():
    assert PROJECTED_STATE == {
        "default": "default",
        "highlighted": "highlighted",
        "active": "highlighted",
        "muted": "default",
    }
    # every state in the lesson vocabulary has a mapping
    assert set(PROJECTED_STATE) == set(get_args(VisualState))

    frames = array_lesson().for_frames()
    assert [e.state for e in frames.steps[0].elements] == ["default"] * 4
    assert [e.state for e in frames.steps[1].elements] == [
        "default", "highlighted", "default", "default"
    ]
    # muted -> default, active -> highlighted
    assert [e.state for e in frames.steps[2].elements] == [
        "default", "default", "highlighted", "default"
    ]


def test_projection_never_emits_the_search_specific_states():
    """They exist in the old contract, but nothing generic can justify them."""
    produced = set(PROJECTED_STATE.values())
    assert "eliminated" not in produced
    assert "found" not in produced


def test_caption_becomes_the_frame_explanation():
    frames = array_lesson().for_frames()
    assert [f.explanation for f in frames.steps] == [
        "The whole range.", "Check the middle.", "The left is out.",
    ]


def test_narration_is_the_fallback_when_a_caption_is_blank():
    """Unreachable after validation; here so an unvalidated lesson still reads."""
    frames = lesson(scenes=[
        scene(scene_id="one", caption="  ", narration="Spoken instead."),
        scene(scene_id="two", caption="Written.", narration="Spoken."),
    ]).for_frames()
    assert frames.steps[0].explanation == "Spoken instead."
    assert frames.steps[1].explanation == "Written."


def test_only_array_elements_are_drawn_when_any_exist():
    """A frame is a row of boxes; a pointer has no faithful place in one."""
    frames = lesson(scenes=[
        scene(scene_id="one", elements=[
            element(id="a1", kind="array", value="4"),
            element(id="lbl", kind="label", value="low"),
            element(id="a2", kind="array", value="8"),
            element(id="ptr", kind="pointer", value="mid", target_id="a1"),
        ]),
        scene(scene_id="two"),
    ]).for_frames()
    assert [e.value for e in frames.steps[0].elements] == ["4", "8"]


def test_a_scene_with_no_array_elements_falls_back_to_all_of_them():
    """The documented compatibility fallback: a stand-in, not a rendering."""
    frames = lesson(scenes=[
        scene(scene_id="one", elements=[
            element(id="n1", kind="node", value="root"),
            element(id="n2", kind="node", value="left"),
            element(id="edge", kind="arrow", value="->", target_id="n2"),
        ]),
        scene(scene_id="two"),
    ]).for_frames()
    assert [e.value for e in frames.steps[0].elements] == [
        "root", "left", "->"
    ]
    assert frames.visual_type == "array", "the old contract is not widened"


def test_a_non_array_lesson_still_projects_to_something_valid():
    """No crash, and the result is structurally fine for the frontend."""
    frames = lesson(scenes=[
        scene(scene_id="one", elements=[
            element(id="c1", kind="code", value="def f(n): return n * f(n-1)"),
        ]),
        scene(scene_id="two", elements=[
            element(id="t1", kind="text", value="Each call waits for the next."),
        ]),
    ]).for_frames()
    assert isinstance(frames, VisualExplanation)
    assert len(frames.steps) == 2
    assert all(f.elements for f in frames.steps)
    assert all(f.explanation.strip() for f in frames.steps)


def test_projection_does_not_mutate_the_source():
    source = array_lesson()
    before = source.model_dump()
    source.for_frames()
    assert source.model_dump() == before


def test_projection_is_repeatable():
    source = array_lesson()
    first = source.for_frames()
    second = source.for_frames()
    assert first.model_dump() == second.model_dump()
    assert first is not second, "a fresh object each time, not a cached one"


def test_two_equal_lessons_project_identically():
    assert array_lesson().for_frames().model_dump() == (
        array_lesson().for_frames().model_dump()
    )


# --------------------------------------------------------------------------
# the agent
# --------------------------------------------------------------------------

def test_create_visual_lesson_asks_gemini_for_a_visual_lesson():
    sent = prompt_from(
        visual_agent,
        lambda: visual_agent.create_visual_lesson(concept(), plan()),
        lesson(),
    )
    assert sent["schema"] is VisualLesson


def test_create_visual_explanation_still_returns_the_old_contract():
    sent = prompt_from(
        visual_agent,
        lambda: visual_agent.create_visual_explanation(concept(), plan()),
        array_lesson(),
    )
    returned = sent["returned"]
    assert isinstance(returned, VisualExplanation)
    assert returned.visual_type == "array"
    assert len(returned.steps) == 3


def test_create_visual_explanation_keeps_its_signature():
    """Every existing caller must keep working, positionally and by keyword."""
    import inspect

    parameters = inspect.signature(
        visual_agent.create_visual_explanation
    ).parameters
    assert list(parameters) == [
        "concept", "plan", "explanation_style", "target_misconception",
        "difficulty", "adaptation_action",
    ]
    for optional in list(parameters)[2:]:
        assert parameters[optional].default is None

    # and the same shape on the new entry point
    assert list(
        inspect.signature(visual_agent.create_visual_lesson).parameters
    ) == list(parameters)


def test_the_agent_validates_before_returning():
    broken = lesson(scenes=[
        scene(scene_id="one", elements=[element(id=" ")]),
        scene(scene_id="two"),
    ])
    rejects(
        lambda: prompt_from(
            visual_agent,
            lambda: visual_agent.create_visual_lesson(concept(), plan()),
            broken,
        ),
        VisualLessonInvalid, "blank id",
    )


def test_the_prompt_names_every_element_kind():
    sent = prompt_from(
        visual_agent,
        lambda: visual_agent.create_visual_lesson(concept(), plan()),
        lesson(),
    )
    for kind in get_args(ElementKind):
        assert kind in sent["prompt"], kind


def test_the_prompt_names_every_state_and_forbids_inventing_more():
    sent = prompt_from(
        visual_agent,
        lambda: visual_agent.create_visual_lesson(concept(), plan()),
        lesson(),
    )
    for state in get_args(VisualState):
        assert state in sent["prompt"], state
    assert "Do not invent states" in sent["prompt"]


def test_the_prompt_forbids_geometry_colour_font_and_timing():
    sent = prompt_from(
        visual_agent,
        lambda: visual_agent.create_visual_lesson(concept(), plan()),
        lesson(),
    )
    prompt = sent["prompt"]
    for banned in ("coordinates", "pixels", "colours", "fonts", "durations",
                   "seconds", "frame rates", "resolution", "codec",
                   "file paths", "URLs"):
        assert banned in prompt, f"{banned} is not explicitly ruled out"
    assert "WHAT IS NOT YOURS TO DECIDE" in prompt
    assert "Describe the teaching" in prompt


def test_the_prompt_demands_stable_ids_across_scenes():
    sent = prompt_from(
        visual_agent,
        lambda: visual_agent.create_visual_lesson(concept(), plan()),
        lesson(),
    )
    prompt = sent["prompt"]
    assert "the SAME id every time" in prompt
    assert "Never reuse an id for a different thing" in prompt
    assert "SAME scene" in prompt


def test_the_prompt_separates_caption_from_narration():
    sent = prompt_from(
        visual_agent,
        lambda: visual_agent.create_visual_lesson(concept(), plan()),
        lesson(),
    )
    prompt = sent["prompt"]
    assert "CAPTION AND NARRATION ARE DIFFERENT THINGS" in prompt
    assert "must not be copies of each other" in prompt


def test_adaptation_instructions_survive_on_the_new_agent():
    """§16 — re_explain and increase_difficulty still read differently."""
    def sent_for(**kwargs):
        return prompt_from(
            visual_agent,
            lambda: visual_agent.create_visual_lesson(
                concept(), plan(), **kwargs
            ),
            lesson(),
        )["prompt"]

    re_explain = sent_for(
        explanation_style="contrast-driven",
        target_misconception="Thinks the array need not be sorted",
        adaptation_action="re_explain",
    )
    assert "RE-explanation" in re_explain
    assert "did not grasp it" in re_explain
    assert "Thinks the array need not be sorted" in re_explain
    assert "contrast-driven" in re_explain
    assert "These instructions come from the Adaptation Agent" in re_explain

    harder = sent_for(difficulty="advanced",
                      adaptation_action="increase_difficulty")
    assert "raise the challenge" in harder
    assert "already shown they understand" in harder
    assert "did not grasp it" not in harder

    plain = sent_for()
    assert "RE-explanation" not in plain
    assert "raise the challenge" not in plain


def test_the_agent_still_has_no_learner_state_dependency():
    """The import boundary, re-checked on the rewritten module."""
    source = pathlib.Path(visual_agent.__file__).read_text(encoding="utf-8")
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    assert imported == {"app.models.learning", "app.services.gemini"}, imported


def test_the_agent_reaches_gemini_only_through_the_service():
    source = pathlib.Path(visual_agent.__file__).read_text(encoding="utf-8")
    assert "generate_structured" in source
    for direct in ("genai.Client", "google.genai", "import requests",
                   "httpx."):
        assert direct not in source, f"{direct} bypasses services/gemini.py"


def test_concept_id_stays_out_of_the_lesson_prompt():
    sent = prompt_from(
        visual_agent,
        lambda: visual_agent.create_visual_lesson(concept(), plan()),
        lesson(),
    )
    assert "Binary Search" in sent["prompt"]
    assert "binary_search" not in sent["prompt"]
    assert "concept_id" not in sent["prompt"]


# --------------------------------------------------------------------------
# orchestration
# --------------------------------------------------------------------------

def test_learn_carries_both_the_lesson_and_the_frames():
    reset()
    install_stubs()
    session = orchestrator.build_learning_session("L001", "Explain it")

    assert session.visual_lesson is not None
    assert isinstance(session.visual_lesson, VisualLesson)
    assert isinstance(session.visual_explanation, VisualExplanation)


def test_the_frames_in_a_session_are_the_projection_of_its_lesson():
    reset()
    install_stubs()
    session = orchestrator.build_learning_session("L001", "Explain it")

    assert (
        session.visual_explanation.model_dump()
        == session.visual_lesson.for_frames().model_dump()
    )


def test_the_lesson_is_generated_once_per_learn():
    reset()
    install_stubs()
    orchestrator.build_learning_session("L001", "Explain it")
    assert captured["lesson_calls"] == 1
    assert captured["lesson_action"] is None, "a first lesson is not adaptive"


def test_re_explain_produces_a_lesson_and_its_projection():
    reset()
    install_stubs()
    session = orchestrator.build_learning_session("L001", "Explain it")
    captured["stub_result"] = result(0.2, "struggling", ["a misconception"])
    captured["stub_decision"] = decision(action="re_explain",
                                         style="analogy-based")
    outcome = answer_all("L001", session)

    assert outcome.next_visual_lesson is not None
    assert captured["lesson_action"] == "re_explain"
    assert (
        outcome.next_visual_explanation.model_dump()
        == outcome.next_visual_lesson.for_frames().model_dump()
    )


def test_increase_difficulty_produces_a_lesson_and_its_projection():
    reset()
    install_stubs()
    session = orchestrator.build_learning_session("L001", "Explain it")
    captured["stub_result"] = result(0.9, "mastered")
    captured["stub_decision"] = decision(action="increase_difficulty",
                                         difficulty="intermediate")
    outcome = answer_all("L001", session)

    assert outcome.next_visual_lesson is not None
    assert captured["lesson_action"] == "increase_difficulty"
    assert (
        outcome.next_visual_explanation.model_dump()
        == outcome.next_visual_lesson.for_frames().model_dump()
    )


def test_the_actions_that_teach_nothing_carry_no_lesson():
    for action in ("move_to_next", "reassess"):
        reset()
        install_stubs()
        session = orchestrator.build_learning_session("L001", "Explain it")
        captured["stub_result"] = result(0.9, "mastered")
        captured["stub_decision"] = decision(action=action)
        outcome = answer_all("L001", session)

        assert outcome.next_visual_lesson is None, action
        assert outcome.next_visual_explanation is None, action


def test_a_re_teach_is_a_different_lesson_not_the_old_one_reused():
    reset()
    install_stubs()
    session = orchestrator.build_learning_session("L001", "Explain it")
    captured["stub_result"] = result(0.2, "struggling")
    captured["stub_decision"] = decision(action="re_explain")
    outcome = answer_all("L001", session)

    assert outcome.next_visual_lesson.title != session.visual_lesson.title
    assert captured["lesson_calls"] == 2


# --------------------------------------------------------------------------
# boundaries that must not have moved
# --------------------------------------------------------------------------

def test_the_assessment_agent_receives_only_the_projection():
    """§17 — the scene graph must not bloat the assessment prompt."""
    reset()
    install_stubs()
    session = orchestrator.build_learning_session("L001", "Explain it")

    handed = captured["assessment_visual"]
    assert isinstance(handed, VisualExplanation)
    assert not isinstance(handed, VisualLesson)
    assert handed.model_dump() == session.visual_explanation.model_dump()


def test_the_adaptation_agent_receives_only_the_projection():
    reset()
    install_stubs()
    session = orchestrator.build_learning_session("L001", "Explain it")
    answer_all("L001", session)
    assert isinstance(captured["adapt_visual"], VisualExplanation)
    assert not isinstance(captured["adapt_visual"], VisualLesson)


def test_the_browser_round_trip_is_unchanged():
    """§18 — RespondRequest must still carry only the old visual shape.

    `learner_id` has gone from this set, and its absence is the point
    rather than a relaxation. The browser used to name the learner whose
    progress a submission moved; identity now comes from the verified
    token, so there is no field here for a caller to put somebody else's
    id in. The visual contract itself is unchanged.
    """
    import main

    fields = main.RespondRequest.model_fields
    assert set(fields) == {
        "concept", "plan", "visual_explanation", "submission"
    }
    assert fields["visual_explanation"].annotation is VisualExplanation
    assert "learner_id" not in main.LearnRequest.model_fields


def test_no_learner_facing_route_carries_a_visual_lesson():
    """The learning flow's HTTP layer never had to learn the new contract.

    This used to assert that main.py had never heard of VisualLesson at
    all. The evaluation route added later takes one in its body on
    purpose — it is a development aid that reports on a lesson handed to
    it — so the check narrows to the part that still matters: no
    learner-facing request or response model mentions it, and neither
    /learn nor /learn/respond touches it.
    """
    import ast

    import main

    for name in ("LearnRequest", "RespondRequest"):
        model = getattr(main, name)
        annotations = {str(f.annotation) for f in model.model_fields.values()}
        assert not any("VisualLesson" in a for a in annotations), name

    tree = ast.parse((BACKEND / "main.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in ("learn", "respond"):
            assert "VisualLesson" not in ast.unparse(node), node.name


def test_main_stayed_http_only():
    """No agent is sequenced in the HTTP layer."""
    source = (BACKEND / "main.py").read_text(encoding="utf-8")
    assert "create_visual_lesson" not in source
    assert "for_frames" not in source


def test_the_frontend_draws_frames_and_never_the_semantic_lesson():
    """§19 — the projection is still what gets drawn.

    Originally this asserted the frontend had no lesson type at all,
    which held for as long as nothing in the browser had any use for
    one. It now does: POST /evaluation/lesson takes a VisualLesson in
    its body, so the developer panel needs the shape to send it.

    The property that actually mattered is unchanged and is what is
    checked here. The frame contract still exists, and no component
    reads a scene — LessonScene appears in the type mirror and nowhere
    else, so nothing in the browser has quietly started interpreting
    the semantic lesson instead of the projection built from it.
    """
    frontend = BACKEND.parent / "frontend" / "src"
    types = (frontend / "api" / "types.ts").read_text(encoding="utf-8")
    assert "interface VisualExplanation" in types
    assert "interface VisualStep" in types
    assert "interface VisualElement" in types

    for path in frontend.rglob("*.ts*"):
        if path.name == "types.ts" or "test" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        assert "LessonScene" not in text, f"{path.name} reads scenes"

    player = (frontend / "components" / "VisualExplanationView.tsx").read_text(
        encoding="utf-8"
    )
    assert "VisualLesson" not in player
    assert "explanation.steps" in player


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
