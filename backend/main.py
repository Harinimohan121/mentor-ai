from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.agents.adaptation import decide_adaptation
from app.agents.assessment import create_assessment, evaluate_answer
from app.agents.concept_analysis import analyze_concept
from app.config import settings
from app.models.learning import (
    AdaptationDecision,
    AdaptationOutcome,
    Assessment,
    AssessmentQuestion,
    AssessmentResult,
    ConceptAnalysis,
    LearningPlan,
    LearningSession,
    VisualExplanation,
)
from app.orchestration.orchestrator import (
    build_learning_session,
    process_learner_answer,
)
from app.services.gemini import generate_reply

app = FastAPI(
    title="Mentor AI",
    description="Multi-Agent AI Platform for Adaptive Visual Learning",
    version="0.1.0"
)

# The frontend is served from its own dev-server origin, so without this
# the browser refuses every call to this API. Origins come from config so
# no host is hardcoded here.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.get("/")
def root():
    return {
        "message": "Mentor AI backend is running!"
    }


class ChatRequest(BaseModel):
    prompt: str


class ChatResponse(BaseModel):
    reply: str


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest):
    """Sanity-check endpoint: sends a prompt straight to Gemini and returns the reply."""
    try:
        reply = generate_reply(request.prompt)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return ChatResponse(reply=reply)


class ConceptRequest(BaseModel):
    prompt: str


@app.post("/agents/concept-analysis", response_model=ConceptAnalysis)
def concept_analysis(request: ConceptRequest):
    """Break a topic/question down into a structured concept map.

    Single-agent debug route — exercises the Concept Analysis Agent in
    isolation. Real learner-facing requests should go through /learn.
    """
    try:
        return analyze_concept(request.prompt)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


class LearnRequest(BaseModel):
    learner_id: str = Field(
        description=(
            "Temporary identifier, e.g. 'L001'. Required so the lesson can "
            "draw on what this learner has studied before; an unknown id "
            "starts a new profile. No authentication yet."
        )
    )
    prompt: str


@app.post("/learn", response_model=LearningSession)
def learn(request: LearnRequest):
    """Teach a concept and ask about it: analyze, plan, visualize, assess.

    main.py doesn't know or care how many agents that takes — it just calls
    the orchestrator.
    """
    try:
        return build_learning_session(request.learner_id, request.prompt)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


class RespondRequest(BaseModel):
    """The learner's answer, plus the session context it belongs to.

    The client passes back what /learn already gave it, which is what lets
    the request itself stay stateless — the only server-side state is the
    learner model, keyed by learner_id.
    """

    learner_id: str = Field(
        description="Temporary identifier, e.g. 'L001'. No authentication yet."
    )
    concept: ConceptAnalysis
    plan: LearningPlan
    visual_explanation: VisualExplanation
    question: AssessmentQuestion
    answer: str


@app.post("/learn/respond", response_model=AdaptationOutcome)
def respond(request: RespondRequest):
    """Grade the learner's answer, decide what changes, and update their profile."""
    try:
        return process_learner_answer(
            request.learner_id,
            request.concept,
            request.plan,
            request.visual_explanation,
            request.question,
            request.answer,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


class AssessmentRequest(BaseModel):
    """Shaped to match a /learn response, so its output can be piped straight in."""

    concept: ConceptAnalysis
    plan: LearningPlan
    visual_explanation: VisualExplanation


@app.post("/agents/assessment", response_model=Assessment)
def assessment(request: AssessmentRequest):
    """Stage 1 debug route: generate questions for an already-taught concept."""
    try:
        return create_assessment(
            request.concept, request.plan, request.visual_explanation
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


class EvaluateAnswerRequest(BaseModel):
    concept: ConceptAnalysis
    question: AssessmentQuestion
    answer: str


@app.post("/agents/assessment/evaluate", response_model=AssessmentResult)
def evaluate(request: EvaluateAnswerRequest):
    """Stage 2 debug route: grade one learner answer and surface misconceptions."""
    try:
        return evaluate_answer(request.concept, request.question, request.answer)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


class AdaptationRequest(BaseModel):
    concept: ConceptAnalysis
    plan: LearningPlan
    visual_explanation: VisualExplanation
    result: AssessmentResult


@app.post("/agents/adaptation", response_model=AdaptationDecision)
def adaptation(request: AdaptationRequest):
    """Debug route: decide what Mentor should change based on performance."""
    try:
        return decide_adaptation(
            request.concept,
            request.plan,
            request.visual_explanation,
            request.result,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc