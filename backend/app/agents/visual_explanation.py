from app.models.learning import ConceptAnalysis, LearningPlan, VisualExplanation
from app.services.gemini import generate_structured

SYSTEM_INSTRUCTION = (
    "You are the Visual Explanation Agent inside Mentor AI, a multi-agent "
    "platform for adaptive visual learning. You receive a structured concept "
    "analysis and a learning plan from earlier agents. Your job is not to "
    "explain the concept in prose, and not to produce an image — it is to "
    "design a step-by-step data visualization a frontend can render "
    "interactively. Currently only visual_type 'array' is supported, so "
    "represent the concept as a sequence of array states: each step is the "
    "full array with every element's state set to default, highlighted, "
    "eliminated, or found, plus a one-sentence explanation of what changed. "
    "Follow the learning plan's step order. If the concept genuinely cannot "
    "be represented as an array, still produce the closest reasonable array "
    "analogy rather than refusing."
)


HOW_TO_IMPLEMENT_THE_PLAN = (
    "\n\nHOW TO IMPLEMENT THE PLAN VISUALLY"
    "\nLet the style and the ordered steps above shape the sequence. These "
    "are illustrations of how common strategies translate into frames, not "
    "templates to copy:"
    "\n- If the plan opens with an analogy or real-world framing, open the "
    "visual there and then transition into the concept's own "
    "representation, rather than starting from abstract notation."
    "\n- If the plan calls for concrete examples, pick a small input where "
    "every transition is visible, and make each frame show why the change "
    "happened."
    "\n- If the plan walks through the procedure step by step, keep that "
    "order and let each frame change visibly from the one before."
    "\n- If the plan reviews a prerequisite, place it before the idea that "
    "depends on it and make the link explicit rather than assuming it."
    "\n- If the plan turns on a contrast or counterexample, make that "
    "comparison visible early: show the case that fails alongside the case "
    "that works, so the difference is what the learner sees."
    "\n- If the plan asks for simpler or more concrete treatment, use a "
    "smaller example and fewer ideas per frame."
    "\n- If the plan is application-focused or more demanding, use a less "
    "guided example and leave more of the reasoning to the learner instead "
    "of re-explaining the basics."
)

VISUAL_VALIDITY_RULES = (
    "\n\nVISUAL VALIDITY RULES"
    "\n- Number the steps from 1 upward with no gaps, in the order the "
    "learner should work through them."
    "\n- Every step needs a non-empty explanation of what changed and why."
    "\n- Keep the elements in the same order between frames unless the "
    "concept itself reorders them."
    "\n- Use 'highlighted' only for what is being examined at that moment."
    "\n- Use 'eliminated' only for elements the procedure has genuinely "
    "ruled out. Never mark an element eliminated while it is still a valid "
    "candidate."
    "\n- Use 'found' only for an element the example actually locates, and "
    "only once the steps have located it."
    "\n- Each frame must follow logically from the previous one; do not "
    "change states without the explanation accounting for it."
    "\n- Keep the example small enough to take in at a glance, and prefer "
    "a visible state change over a long sentence."
)

OUTPUT_BOUNDARY = (
    "\n\nOUTPUT REQUIREMENTS"
    "\nThe learner reads this explanation. Do not infer or mention their "
    "learning history, do not invent misconceptions they might hold, and "
    "do not refer to internal application fields."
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
        "steps. Use more or fewer visual frames where that serves clarity "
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
            f"steps confront it head on: {target_misconception}"
        )
    if explanation_style:
        block += f"\n- Use this explanation style instead: {explanation_style}"
    if difficulty:
        block += f"\n- Pitch the steps at this difficulty: {difficulty}"

    block += (
        "\n\nThese instructions come from the Adaptation Agent, which chose "
        "them from the learner's assessment — evidence you cannot see. "
        "Carry them out. It is not yours to judge whether the learner is "
        "struggling, which misconception matters, or whether the "
        "difficulty should change; those are already decided."
    )
    return block


def create_visual_explanation(
    concept: ConceptAnalysis,
    plan: LearningPlan,
    explanation_style: str | None = None,
    target_misconception: str | None = None,
    difficulty: str | None = None,
    adaptation_action: str | None = None,
) -> VisualExplanation:
    """Ask Gemini to turn a ConceptAnalysis + LearningPlan into a step-by-step visual.

    The LearningPlan is the teaching strategy, already chosen from learner
    evidence by the Planner. This agent implements it and makes no second
    adaptation decision of its own: it never sees learner history, so it
    cannot profile the learner or judge their mastery, and it must not
    invent either.

    The four optional arguments carry an AdaptationDecision's instructions,
    the one case where teaching direction arrives from somewhere other
    than the plan. `adaptation_action` says which decision they came from,
    because re_explain and increase_difficulty mean opposite things about
    how the learner performed. Omitting them — as /learn does — leaves the
    prompt to the plan alone.
    """
    prompt = (
        "Design a step-by-step array visualization that carries out the "
        "learning plan below.\n\n"
        f"CONCEPT INFORMATION\n{concept.for_prompt()}"
        + _plan_for_prompt(plan)
        + HOW_TO_IMPLEMENT_THE_PLAN
        + VISUAL_VALIDITY_RULES
        + OUTPUT_BOUNDARY
    )

    if explanation_style or target_misconception or difficulty:
        prompt += _adaptation_block(
            adaptation_action, explanation_style, target_misconception,
            difficulty,
        )

    return generate_structured(
        prompt=prompt,
        schema=VisualExplanation,
        system_instruction=SYSTEM_INSTRUCTION,
    )
