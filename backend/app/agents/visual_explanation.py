"""The Visual Explanation Agent: what does this concept look like?

Produces a VisualLesson — a sequence of scenes describing what is on
screen and what to say about it, semantically. It does not produce an
image, a video, or any geometry: nothing here knows about pixels,
colours, fonts or seconds, and the prompt says so explicitly, because a
model asked for coordinates would invent different ones every run and
could not be held to a layout it cannot see.

create_visual_explanation() remains the public entry point the rest of
the system calls. It now projects the lesson down to the older frame
contract the frontend renders, so there is one generated artifact rather
than two that drift.
"""

from app.models.learning import (
    ConceptAnalysis,
    LearningPlan,
    VisualExplanation,
    VisualLesson,
    validate_visual_lesson,
)
from app.services.gemini import generate_structured

SYSTEM_INSTRUCTION = (
    "You are the Visual Explanation Agent inside Mentor AI, a multi-agent "
    "platform for adaptive visual learning. You receive a structured "
    "concept analysis and a learning plan from earlier agents. Your job is "
    "not to explain the concept in prose, and not to produce an image — it "
    "is to design a visual lesson: an ordered sequence of scenes, each "
    "describing everything on screen at that moment and what should be "
    "said about it.\n\n"
    "Describe what things ARE, never where they are or what they look "
    "like. You are writing for a renderer that decides layout, size, "
    "colour, font and pacing for itself. Saying 'an array of six values "
    "with the middle one highlighted' is your job; saying 'a blue "
    "rectangle at x=421' is not, and would be discarded.\n\n"
    "Follow the learning plan's order and intent. If the concept genuinely "
    "resists visualization, still produce the closest honest "
    "representation rather than refusing."
)


ELEMENT_VOCABULARY = (
    "\n\nWHAT YOU CAN PUT ON SCREEN"
    "\nEvery element has a kind. Use the one that says what the thing "
    "actually is:"
    "\n- array    a sequence of values shown in order, one box each"
    "\n- text     a sentence or phrase standing on its own"
    "\n- pointer  an indicator aimed at another element; set target_id"
    "\n- label    a short name attached to something, e.g. 'low', 'head'; "
    "set target_id to what it names (parent_id is only for groups)"
    "\n- group    a container holding other elements; they set parent_id"
    "\n- arrow    a connection from one element to another; set target_id"
    "\n- code     a line or short block of code"
    "\n- stack    a last-in-first-out pile of values. List the items in "
    "push order: the first stack element is the bottom, the last is the top"
    "\n- node     one vertex of a tree, graph or linked structure"
    "\n\nEvery element also has a state:"
    "\n- default      present, but not what the learner should look at"
    "\n- highlighted  what the learner should look at right now"
    "\n- active       taking part in what is happening in this scene"
    "\n- muted        deliberately out of play for now"
    "\n\nThese four are all there is. They are deliberately generic, so "
    "the same vocabulary describes a search, a recursion, a sort, a stack "
    "and a class diagram. Do not invent states such as 'eliminated', "
    "'found', 'visited' or 'sorted' — say what you mean with the four "
    "above and put the meaning into the caption and narration, which is "
    "where the learner actually reads it."
)

IDENTITY_RULES = (
    "\n\nELEMENT IDS — THE MOST IMPORTANT RULE HERE"
    "\nEvery element needs an id, and an id names ONE thing for the whole "
    "lesson."
    "\n- When the same logical object appears in several scenes, give it "
    "the SAME id every time. An array cell that is 'array_3' in scene 1 is "
    "'array_3' in scene 4, even though its state has changed. This is how "
    "the system knows to move and restyle that box rather than throw it "
    "away and draw a new one — get it wrong and the lesson will not "
    "animate, it will flicker."
    "\n- Never reuse an id for a different thing. If 'mid' is a pointer, "
    "it is a pointer in every scene it appears in; do not later use 'mid' "
    "for a value or a label."
    "\n- Within one scene, each id appears at most once."
    "\n- Use ids that say what the thing is: 'array_0', 'low_pointer', "
    "'recursion_frame_2', 'node_left'. Not 'e1', 'x', 'thing3'."
    "\n- parent_id and target_id must name an element that exists in the "
    "SAME scene. A pointer whose target is absent points at nothing."
)

SCENE_RULES = (
    "\n\nVISUAL VALIDITY RULES"
    "\n- Give each scene every element that should be on screen at that "
    "moment, not just the ones that changed. A scene has to stand on its "
    "own."
    "\n- Order the scenes as the learner should meet them, and make each "
    "one follow visibly from the one before."
    "\n- Set each scene's purpose honestly: setup to establish the "
    "starting picture, step to advance the procedure, contrast to show a "
    "failing case beside a working one, result for the outcome, recap to "
    "draw the idea together."
    "\n- Write at least two scenes; a single picture is not a lesson. "
    "Around four to seven is usually right — enough for each change to be "
    "one idea, few enough to hold attention."
    "\n- Keep elements in the same order between scenes unless the concept "
    "itself reorders them."
    "\n- Mark at most one or two scenes with emphasis 'key': the ones the "
    "whole explanation turns on."
    "\n- Keep the example small enough to take in at a glance."
)

CAPTION_AND_NARRATION = (
    "\n\nCAPTION AND NARRATION ARE DIFFERENT THINGS"
    "\nEvery scene needs both, and they must not be copies of each other."
    "\n- caption is read on screen, at a glance, while looking at the "
    "diagram. A phrase or one short sentence. 'The right half is out of "
    "range.'"
    "\n- narration is heard, not skimmed. Write the full teaching sentence "
    "or two you would actually say out loud — what changed, and WHY it "
    "changed. 'Because the target is smaller than the middle value, every "
    "element to its right must also be too large, so that whole half can "
    "be set aside.'"
    "\n- The narration is where the teaching happens. If a learner "
    "listened with their eyes shut, the narration alone should still "
    "explain the concept."
)

RENDERER_BOUNDARY = (
    "\n\nWHAT IS NOT YOURS TO DECIDE"
    "\nA renderer turns this lesson into something watchable, and it owns "
    "every presentation decision. Do not produce, mention or assume any "
    "of the following — there are no fields for them and they would be "
    "discarded:"
    "\n- positions or coordinates of any kind: x, y, rows, columns, "
    "pixels, percentages, 'on the left', 'at the top'"
    "\n- sizes: width, height, spacing, margins, scale"
    "\n- colours, fonts, font sizes, borders, opacity, z-order, themes"
    "\n- timing: durations, seconds, milliseconds, start or end times, "
    "frame rates, 'pause for two seconds', 'slowly'"
    "\n- media settings: resolution, codec, bitrate, aspect ratio"
    "\n- file paths, URLs, image names, storage keys"
    "\n- animation mechanics: easing, fades, slides, transitions, tweens"
    "\nDescribe the teaching. Everything above follows from it."
)


HOW_TO_IMPLEMENT_THE_PLAN = (
    "\n\nHOW TO IMPLEMENT THE PLAN VISUALLY"
    "\nLet the style and the ordered steps above shape the sequence. These "
    "are illustrations of how common strategies translate into scenes, not "
    "templates to copy:"
    "\n- If the plan opens with an analogy or real-world framing, open the "
    "visual there and then transition into the concept's own "
    "representation, rather than starting from abstract notation."
    "\n- If the plan calls for concrete examples, pick a small input where "
    "every transition is visible, and make each scene show why the change "
    "happened."
    "\n- If the plan walks through the procedure step by step, keep that "
    "order and let each scene change visibly from the one before."
    "\n- If the plan reviews a prerequisite, place it before the idea that "
    "depends on it and make the link explicit rather than assuming it."
    "\n- If the plan turns on a contrast or counterexample, make that "
    "comparison visible early: show the case that fails alongside the case "
    "that works, so the difference is what the learner sees."
    "\n- If the plan asks for simpler or more concrete treatment, use a "
    "smaller example and fewer ideas per scene."
    "\n- If the plan is application-focused or more demanding, use a less "
    "guided example and leave more of the reasoning to the learner instead "
    "of re-explaining the basics."
)

OUTPUT_BOUNDARY = (
    "\n\nOUTPUT REQUIREMENTS"
    "\nThe learner reads and hears this explanation. Do not infer or "
    "mention their learning history, do not invent misconceptions they "
    "might hold, and do not refer to internal application fields."
)


def _plan_for_prompt(plan: LearningPlan) -> str:
    """Render the plan as an instruction to carry out, not raw data.

    Sent as labelled text rather than a JSON dump so the ordering is
    unmistakable and each field arrives with its role stated: the steps
    are priorities to follow, the style is the approach to adopt, and
    the count is only an estimate.
    """
    steps = "\n".join(
        f"    {number}. {step}" for number, step in enumerate(plan.steps, 1)
    )
    return (
        "\n\nLEARNING PLAN TO IMPLEMENT"
        "\nThis plan is the teaching strategy the Learning Planner chose "
        "for this learner, based on evidence you do not see. Implement its "
        "intent. Do not replace it with a generic walkthrough of the "
        "concept."
        f"\n- Intended instructional approach: {plan.explanation_style}"
        f"\n- Ordered teaching steps, to be followed in this order:\n{steps}"
        f"\n- Planning hint: the planner estimated {plan.estimated_steps} "
        "steps. Use more or fewer scenes where that serves clarity "
        "— the plan's intent matters more than the count."
    )


def _adaptation_block(
    action: str | None,
    explanation_style: str | None,
    target_misconception: str | None,
    difficulty: str | None,
) -> str:
    """Render an AdaptationDecision as instructions to carry out.

    The framing depends on which action was decided, because the two that
    reach here mean opposite things about the learner. Telling a model
    that someone "did not grasp it" when they in fact just demonstrated
    mastery would produce exactly the remedial re-teaching the decision
    was trying to avoid.
    """
    if action == "increase_difficulty":
        opening = (
            "\n\nADAPTATION DECISION TO IMPLEMENT — raise the challenge"
            "\nThe learner has already shown they understand this concept "
            "at its current level. Do not re-teach it as though they "
            "struggled and do not repeat the basics. Build a more "
            "demanding treatment of the same concept: a less guided "
            "example, an application, or a case that stretches the idea."
        )
    else:
        # re_explain, and the legacy call shape that passes hints with no
        # action named.
        opening = (
            "\n\nADAPTATION DECISION TO IMPLEMENT — RE-explanation"
            "\nThe learner already worked through a visualization of this "
            "concept and did not grasp it, so do not simply restate the "
            "previous approach:"
        )

    block = opening
    if target_misconception:
        block += (
            "\n- Specifically correct this misconception, making the "
            f"scenes confront it head on: {target_misconception}"
        )
    if explanation_style:
        block += f"\n- Use this explanation style instead: {explanation_style}"
    if difficulty:
        block += f"\n- Pitch the scenes at this difficulty: {difficulty}"

    block += (
        "\n\nThese instructions come from the Adaptation Agent, which chose "
        "them from the learner's assessment — evidence you cannot see. "
        "Carry them out. It is not yours to judge whether the learner is "
        "struggling, which misconception matters, or whether the "
        "difficulty should change; those are already decided."
    )
    return block


def create_visual_lesson(
    concept: ConceptAnalysis,
    plan: LearningPlan,
    explanation_style: str | None = None,
    target_misconception: str | None = None,
    difficulty: str | None = None,
    adaptation_action: str | None = None,
) -> VisualLesson:
    """Ask Gemini to turn a ConceptAnalysis + LearningPlan into a visual lesson.

    The LearningPlan is the teaching strategy, already chosen from learner
    evidence by the Planner. This agent implements it and makes no second
    adaptation decision of its own: it never sees learner history, so it
    cannot profile the learner or judge their mastery, and it must not
    invent either.

    The four optional arguments carry an AdaptationDecision's instructions,
    the one case where teaching direction arrives from somewhere other
    than the plan. `adaptation_action` says which decision they came from,
    because re_explain and increase_difficulty mean opposite things about
    how the learner performed. Omitting them — as a first lesson does —
    leaves the prompt to the plan alone.

    The lesson is validated before being returned, so a lesson with
    dangling references or blank narration fails here rather than
    reaching a renderer.
    """
    prompt = (
        "Design a visual lesson that carries out the learning plan below.\n\n"
        f"CONCEPT INFORMATION\n{concept.for_prompt()}"
        + _plan_for_prompt(plan)
        + ELEMENT_VOCABULARY
        + IDENTITY_RULES
        + CAPTION_AND_NARRATION
        + HOW_TO_IMPLEMENT_THE_PLAN
        + SCENE_RULES
        + RENDERER_BOUNDARY
        + OUTPUT_BOUNDARY
    )

    if explanation_style or target_misconception or difficulty:
        prompt += _adaptation_block(
            adaptation_action, explanation_style, target_misconception,
            difficulty,
        )

    lesson = generate_structured(
        prompt=prompt,
        schema=VisualLesson,
        system_instruction=SYSTEM_INSTRUCTION,
    )
    return validate_visual_lesson(lesson)


def create_visual_explanation(
    concept: ConceptAnalysis,
    plan: LearningPlan,
    explanation_style: str | None = None,
    target_misconception: str | None = None,
    difficulty: str | None = None,
    adaptation_action: str | None = None,
) -> VisualExplanation:
    """The frames the current frontend renders, for callers that want only those.

    Unchanged signature and return type: everything that called this
    before still gets exactly what it got before. What changed is where
    the frames come from — the agent now generates the richer lesson and
    this projects it down, so the two descriptions cannot disagree.

    Callers that will eventually feed a renderer should use
    create_visual_lesson() and project themselves, so the lesson is not
    generated and then thrown away.
    """
    return create_visual_lesson(
        concept,
        plan,
        explanation_style=explanation_style,
        target_misconception=target_misconception,
        difficulty=difficulty,
        adaptation_action=adaptation_action,
    ).for_frames()
