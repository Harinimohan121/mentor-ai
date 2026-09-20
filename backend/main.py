from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.agents.adaptation import decide_adaptation
from app.agents.assessment import create_assessment, evaluate_assessment
from app.agents.concept_analysis import analyze_concept
from app.agents.concept_explanation import create_concept_explanation
from app.config import settings
from app.models.learning import (
    AdaptationDecision,
    AdaptationOutcome,
    Assessment,
    AssessmentResult,
    AssessmentSubmission,
    ConceptAnalysis,
    ConceptExplanation,
    LearningPlan,
    LearningSession,
    SubmittedAnswer,
    VisualExplanation,
    VisualLesson,
    grade_submission,
)
from app.orchestration.orchestrator import (
    build_learning_session,
    process_assessment_submission,
)
from app.models.video import LessonVideo
from app.services import observability, video_jobs, video_storage
from app.services.evaluation import EvaluationResult, evaluate_visual_lesson
from app.services.assessment_store import UnknownAssessment
from app.services.gemini import generate_reply
from app.services.tts import configure_from_settings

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

# Choose the narrator once, from configuration, rather than per render.
# Defaults to the silent stand-in, so a fresh checkout produces silent
# videos rather than failing to start.
configure_from_settings()

# Workflow events are emitted through a library logger, which has no
# handler of its own until something attaches one. Without this they are
# produced and dropped.
observability.configure_logging()


@app.middleware("http")
async def correlate_requests(request, call_next):
    """Tag every event from one request with the same handle.

    Follows the request rather than the thread, so a background render
    started while handling it inherits the id and the whole workflow —
    lesson, job, assessment, adaptation, next video — can be read back
    as one story from the log.

    Observability only. It never reaches the renderer: a video must
    depend on its lesson and nothing else, and an id that changes per
    request would make identical lessons produce different bytes.
    """
    with observability.correlate() as correlation_id:
        response = await call_next(request)
        response.headers["X-Correlation-Id"] = correlation_id
        return response


@app.get("/")
def root():
    return {
        "message": "Mentor AI backend is running!"
    }


@app.get("/videos/{filename}")
def video(filename: str):
    """Serve one rendered lesson video.

    Deliberately a route rather than a StaticFiles mount. A mount serves
    whatever is under a directory and trusts the path it is given; this
    hands the name to the storage layer, which will only return a file
    when the name is a bare generated id, the resolved path is still
    inside its own directory, and the file exists. Everything else is a
    404 — including a traversal attempt, which gets the same answer as a
    typo so nothing is learned from the difference.

    Nothing outside generated_videos is reachable: source, .env, tests
    and temporary files are not under a mount because there is no mount.
    """
    path = video_storage.storage.resolve(filename)
    if path is None:
        raise HTTPException(status_code=404, detail="No such video.")

    return FileResponse(
        path,
        media_type="video/mp4",
        # Inline so the browser plays it in the page rather than
        # offering a download.
        headers={"Content-Disposition": f'inline; filename="{path.name}"'},
    )


@app.get("/video-jobs/{job_id}", response_model=LessonVideo)
def video_job(job_id: str):
    """How a lesson's video is getting on.

    The browser polls this while a job is queued or rendering and stops
    as soon as it is ready or failed. Nothing here starts work: asking
    about a job is not asking for one, so polling can never cause a
    render.

    A failed job answers 200 with status 'failed', not an error status —
    the question 'how is it going' was answered successfully, and the
    answer is bad news. Only an unknown handle is a 404.
    """
    found = video_jobs.jobs.get(job_id)
    if found is None:
        raise HTTPException(status_code=404, detail="No such video job.")
    return found


class LessonEvaluationResponse(BaseModel):
    """A deterministic report on one lesson. Engineering evidence only."""

    subject: str
    passed: bool
    summary: str
    checks: list[dict]
    metrics: dict


@app.post("/evaluation/lesson", response_model=LessonEvaluationResponse)
def evaluate_lesson(lesson: VisualLesson):
    """Run the structural checks over a posted VisualLesson.

    A development and dissertation aid, deliberately outside the learning
    flow: it takes a lesson in the body, touches no learner, reads no
    stored state and returns only what it could determine from the lesson
    itself. Nothing here is a quality score — the checks are named facts
    that held or did not.
    """
    report: EvaluationResult = evaluate_visual_lesson(lesson)
    return LessonEvaluationResponse(
        subject=report.subject,
        passed=report.passed,
        summary=report.summary(),
        checks=[
            {"name": c.name, "severity": c.severity, "detail": c.detail}
            for c in report.checks
        ],
        metrics=report.metrics,
    )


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
    """A whole completed assessment, plus the session context it belongs to.

    The client passes back what /learn already gave it, which is what lets
    the request itself stay stateless for everything that is safe to send.
    The assessment is the exception: its answer key never went to the
    browser, so the submission names it by handle and the server looks it
    up.

    One request is one attempt. Every question is answered here and
    submitted together, so the learner model records a single attempt
    rather than one per question.
    """

    learner_id: str = Field(
        description="Temporary identifier, e.g. 'L001'. No authentication yet."
    )
    concept: ConceptAnalysis
    plan: LearningPlan
    visual_explanation: VisualExplanation
    submission: AssessmentSubmission


@app.post("/learn/respond", response_model=AdaptationOutcome)
def respond(request: RespondRequest):
    """Mark the assessment, decide what changes, and update their profile."""
    try:
        return process_assessment_submission(
            request.learner_id,
            request.concept,
            request.plan,
            request.visual_explanation,
            request.submission,
        )
    except UnknownAssessment as exc:
        # The handle is the client's to get right, and the usual cause is
        # a server restart rather than a bug — 404 rather than 500 so the
        # frontend can tell the learner to start the lesson again.
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


class ExplanationRequest(BaseModel):
    concept: ConceptAnalysis


@app.post("/agents/concept-explanation", response_model=ConceptExplanation)
def concept_explanation(request: ExplanationRequest):
    """Debug route: write the structured explanation for one concept.

    Unpersonalized — no learner context is passed, so this is the plain
    explanation rather than the one /learn produces for a given learner.
    """
    try:
        return create_concept_explanation(request.concept)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


class AssessmentRequest(BaseModel):
    """Shaped to match a /learn response, so its output can be piped straight in."""

    concept: ConceptAnalysis
    plan: LearningPlan
    visual_explanation: VisualExplanation
    explanation: ConceptExplanation | None = None


@app.post("/agents/assessment", response_model=Assessment)
def assessment(request: AssessmentRequest):
    """Stage 1 debug route: generate questions for an already-taught concept.

    Returns the FULL assessment, answer key included. That is the point
    of a debug route and the reason it is not the one the frontend uses:
    /learn returns the learner-facing view instead.
    """
    try:
        return create_assessment(
            request.concept,
            request.plan,
            request.visual_explanation,
            explanation=request.explanation,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


class EvaluateAssessmentRequest(BaseModel):
    """Debug shape: the assessment is passed in rather than looked up.

    /learn/respond names a stored assessment by handle so the key stays
    server-side. Here the caller already has the full assessment — they
    just generated it — so it goes in the body and no store is involved.
    """

    concept: ConceptAnalysis
    assessment: Assessment
    answers: list[SubmittedAnswer]


@app.post("/agents/assessment/evaluate", response_model=AssessmentResult)
def evaluate(request: EvaluateAssessmentRequest):
    """Stage 2 debug route: mark a completed set and read what it shows."""
    try:
        submission = AssessmentSubmission(
            assessment_id="debug", answers=request.answers
        )
        review = grade_submission(request.assessment, submission)
        return evaluate_assessment(request.concept, review)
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