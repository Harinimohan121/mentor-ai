"""Coordinates the agent pipeline so main.py doesn't have to.

Today: Concept Analysis -> Learning Planner -> Visual Explanation.
Later: fan out to Assessment, then Adaptation.
main.py should only ever call functions from this module for multi-agent
flows; it should never import two agents itself and call them in sequence.
"""

from app.agents.concept_analysis import analyze_concept
from app.agents.learning_planner import create_learning_plan
from app.agents.visual_explanation import create_visual_explanation
from app.models.learning import LearningSession


def build_learning_session(prompt: str) -> LearningSession:
    """Run a learner's topic/question through the full pipeline available so far."""
    concept = analyze_concept(prompt)
    plan = create_learning_plan(concept)
    visual_explanation = create_visual_explanation(concept, plan)
    return LearningSession(concept=concept, plan=plan, visual_explanation=visual_explanation)
