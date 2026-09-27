import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.agents.adaptation import decide_adaptation
from app.agents.assessment import create_assessment, evaluate_assessment
from app.agents.concept_analysis import analyze_concept
from app.agents.concept_explanation import create_concept_explanation
from app.config import settings
from app.agents.adaptation import AdaptationDecisionInvalid
from app.models.learning import (
    AdaptationDecision,
    AdaptationOutcome,
    Assessment,
    AssessmentInvalid,
    AssessmentResult,
    AssessmentResultInvalid,
    AssessmentSubmission,
    AssessmentSubmissionInvalid,
    ConceptAnalysis,
    ConceptExplanation,
    ConceptExplanationInvalid,
    LearningPlan,
    LearningSession,
    SubmittedAnswer,
    VisualExplanation,
    VisualLesson,
    VisualLessonInvalid,
    grade_submission,
)
from app.auth import AuthenticatedUser, get_current_user
from app.db import video_job_repo
from app.db.session import configure as configure_database
from app.db.session import is_configured as database_configured
from app.models.video import LessonVideo
from app.orchestration.orchestrator import (
    build_learning_session,
    process_assessment_submission,
)
from app.services import (
    assessment_store,
    learner_model,
    observability,
    video_jobs,
    video_storage,
)
from app.services.assessment_store import UnknownAssessment
from app.services.evaluation import EvaluationResult, evaluate_visual_lesson
from app.services.gemini import generate_reply
from app.services.llm_errors import classify
from app.services.tts import configure_from_settings

logger = logging.getLogger("mentor.api")

# What a caller is told when something inside fails.
#
# Deliberately one fixed sentence. Routes used to answer with str(exc),
# which reads fine for a Gemini timeout and very badly for a database
# error: SQLAlchemy renders those with the statement and its bound
# parameters attached, and on the assessment path those parameters are
# the learner's answers and the stored assessment — answer key included.
# A 500 is not a place to publish either.
INTERNAL_FAILURE = "Something went wrong handling this request."


class Failure(BaseModel):
    """What a client is told when a request cannot be completed.

    Mentor's own contract, and deliberately small. `code` is what a client
    branches on; it never names the provider or its exception type, so the
    frontend is not coupled to which model happens to be behind the API.
    `retryable` says whether sending the same request again could
    reasonably work — true for a timeout, false for an exhausted quota or
    a missing key, where an inviting "try again" button would only
    produce the same failure faster.

    Sent as the `detail` of an HTTPException, which is FastAPI's own
    convention for error bodies.
    """

    code: str
    message: str
    retryable: bool


# code -> (HTTP status, what the learner is told, whether to offer retry)
#
# The statuses describe Mentor's position, not the provider's: an
# exhausted upstream quota is 503 here, not 429, because this client did
# nothing wrong and is not the one being rate-limited.
FAILURES: dict[str, tuple[int, str, bool]] = {
    "UPSTREAM_TEMPORARY": (
        503,
        "Mentor couldn't reach its AI service just now. Please try again "
        "in a moment.",
        True,
    ),
    "UPSTREAM_QUOTA": (
        503,
        "Mentor's AI service is temporarily unavailable. Please try again "
        "later.",
        False,
    ),
    "UPSTREAM_INVALID_OUTPUT": (
        502,
        "Mentor received an incomplete lesson from its AI service. Trying "
        "again usually works.",
        True,
    ),
    "CONFIGURATION": (
        500,
        "Mentor isn't configured correctly, so it can't prepare lessons "
        "right now.",
        False,
    ),
    "INVALID_REQUEST": (
        422,
        "That submission doesn't match the assessment it was sent for.",
        False,
    ),
    "INTERNAL": (500, INTERNAL_FAILURE, True),
}

# Model output that arrived but broke its contract. Raised by the
# validators after a successful call, so they are the model's failure,
# not Mentor's, and a fresh generation may well pass.
_CONTRACT_FAILURES = (
    ConceptExplanationInvalid,
    VisualLessonInvalid,
    AssessmentInvalid,
    AssessmentResultInvalid,
    AdaptationDecisionInvalid,
)

_KIND_TO_CODE = {
    "temporary": "UPSTREAM_TEMPORARY",
    "quota": "UPSTREAM_QUOTA",
    "configuration": "CONFIGURATION",
    "invalid_output": "UPSTREAM_INVALID_OUTPUT",
}


def failure_code(exc: BaseException) -> str:
    """Which entry of FAILURES this exception is."""
    upstream = classify(exc)
    if upstream is not None:
        return _KIND_TO_CODE[upstream.kind]
    if isinstance(exc, _CONTRACT_FAILURES):
        return "UPSTREAM_INVALID_OUTPUT"
    if isinstance(exc, AssessmentSubmissionInvalid):
        return "INVALID_REQUEST"
    return "INTERNAL"


def failed(where: str, exc: Exception) -> HTTPException:
    """Log what actually happened; tell the caller what kind of thing it was.

    The caller gets a code, one fixed sentence and whether retrying makes
    sense — never the exception's own text. That text is where a provider
    payload, a SQL statement with its parameters, or a stored answer key
    would appear, and a response is not a place to publish any of them.

    The correlation id already on this request ties the two together, so
    the detail is one grep away for whoever runs the server. Upstream
    failures are logged as warnings with their kind and status rather than
    as tracebacks: a model timing out is an event, not a defect.
    """
    code = failure_code(exc)
    status, message, retryable = FAILURES[code]

    if code.startswith("UPSTREAM_") or code == "CONFIGURATION":
        upstream = classify(exc)
        observability.event(
            observability.LLM_UNAVAILABLE,
            route=where,
            code=code,
            provider_status=upstream.status if upstream else None,
        )
        logger.warning(
            "%s failed: %s (provider status %s)",
            where, code, upstream.status if upstream else None,
            exc_info=code in ("CONFIGURATION", "UPSTREAM_INVALID_OUTPUT"),
        )
    elif code == "INVALID_REQUEST":
        logger.info("%s refused an invalid submission", where)
    else:
        logger.exception("%s failed", where)

    return HTTPException(
        status_code=status,
        detail=Failure(code=code, message=message, retryable=retryable).model_dump(),
    )


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Connect, install the persistent stores, and settle dead jobs.

    Running without a database is still supported and still tested: the
    stores stay in memory and the project behaves exactly as it did
    before this phase. What changes when DATABASE_URL is set is where a
    learner's progress goes, not what happens to it.

    The reconciliation matters more than it looks. A row saying
    'rendering' does not keep a Python thread alive — the render died
    with the process that was running it — so anything still queued or
    rendering at startup is marked failed. That is both true and a
    transition the job state machine already allows, and it means a
    learner is told their video did not arrive instead of watching a
    status that can never change again.
    """
    if not database_configured():
        logger.warning(
            "DATABASE_URL is not set: learner progress will be kept in "
            "memory and lost when this process stops"
        )
    else:
        configure_database()
        learner_model.use_store(learner_model.DatabaseLearnerStore())
        assessment_store.use_store(assessment_store.DatabaseAssessmentStore())
        settled = video_job_repo.reconcile_interrupted()
        logger.info(
            "persistence ready; %d interrupted video job(s) settled", settled
        )

    yield


app = FastAPI(
    lifespan=lifespan,
    title="Mentor AI",
    description="Multi-Agent AI Platform for Adaptive Visual Learning",
    version="0.2.0",
)

# Every learning route below depends on this. Written once, at the
# router, so that protecting a route is not something each handler has
# to remember to do — and so that reading this file tells you which
# routes are public, because those are the ones that say nothing.
AUTHENTICATED = Depends(get_current_user)

# The frontend is served from its own dev-server origin, so without this
# the browser refuses every call to this API. Origins come from config so
# no host is hardcoded here.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST"],
    # Authorization is not a CORS-safelisted request header, so a
    # browser will not send the bearer token unless it is named here.
    allow_headers=["Content-Type", "Authorization"],
    # Without this the correlation id below is sent and unreadable. A
    # browser only lets a cross-origin caller see the safelisted response
    # headers unless the server names the others, so a header added for
    # clients that no client can read is no header at all.
    expose_headers=["X-Correlation-Id"],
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

    Deliberately NOT behind authentication, and worth being explicit
    about why. A <video> element cannot send an Authorization header, so
    protecting this would mean fetching whole files through JavaScript
    into blob URLs — which breaks range requests, and therefore seeking.
    What stands in its place is that the name is unguessable and the
    content is not personal: a video id is a digest of the lesson it
    renders, so the same lesson produces the same file for everyone and
    the file holds no learner data. Knowing a learner's id, token or
    email gets you no closer to a filename. This is a documented
    trade-off rather than an oversight; see the README.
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
def video_job(job_id: str, user: AuthenticatedUser = AUTHENTICATED):
    """How a lesson's video is getting on.

    The browser polls this while a job is queued or rendering and stops
    as soon as it is ready or failed. Nothing here starts work: asking
    about a job is not asking for one, so polling can never cause a
    render.

    Scoped to the caller. A job id is a digest of the lesson, so two
    learners taught the same lesson share one — but each has their own
    record of it, and a job this learner was never given is a 404
    rather than somebody else's progress.

    Two places to look, in order. This process knows about jobs it is
    running; the database knows about jobs it ran before the last
    restart, including the ones it has since marked failed because the
    thread rendering them is gone.

    A failed job answers 200 with status 'failed', not an error status —
    the question 'how is it going' was answered successfully, and the
    answer is bad news. Only an unknown handle is a 404.
    """
    found = video_jobs.jobs.get(job_id)
    if found is not None and video_jobs.jobs.is_owned(job_id):
        # A job this process is running for other people is not this
        # learner's to read. A job nobody is recorded against predates
        # any learner being attached to it, which happens only in tests
        # and in a render triggered directly.
        if not video_jobs.jobs.is_owned_by(job_id, user.learner_id):
            found = None

    if found is None and database_configured():
        found = video_job_repo.find(user.learner_id, job_id)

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
def evaluate_lesson(
    lesson: VisualLesson, user: AuthenticatedUser = AUTHENTICATED
):
    """Run the structural checks over a posted VisualLesson.

    A development and dissertation aid, deliberately outside the learning
    flow: it takes a lesson in the body, touches no learner, reads no
    stored state and returns only what it could determine from the lesson
    itself. Nothing here is a quality score — the checks are named facts
    that held or did not.

    Authenticated all the same. It touches no learner data, so this is
    not about isolation — it is that running the renderer's layout pass
    on an arbitrary posted document is work, and work this API does on
    request should be work somebody signed in asked for.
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


class CurrentUserResponse(BaseModel):
    """Who the backend believes you are.

    Exists so the frontend can confirm that the token Supabase issued is
    one this API actually accepts, which is a different question from
    whether the browser has a session. Carries nothing that was not
    already in the token the caller sent.
    """

    user_id: str
    email: str | None = None


@app.get("/me", response_model=CurrentUserResponse)
def me(user: AuthenticatedUser = AUTHENTICATED):
    """Confirm this token is accepted, and say who it names."""
    return CurrentUserResponse(user_id=user.user_id, email=user.email)


class ChatRequest(BaseModel):
    prompt: str


class ChatResponse(BaseModel):
    reply: str


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest, user: AuthenticatedUser = AUTHENTICATED):
    """Sanity-check endpoint: sends a prompt straight to Gemini and returns the reply.

    Authenticated like every other route that spends model quota. A
    debug endpoint is still a way to make this project pay for somebody
    else's prompts.
    """
    try:
        reply = generate_reply(request.prompt)
    except Exception as exc:
        raise failed("chat", exc) from exc
    return ChatResponse(reply=reply)


class ConceptRequest(BaseModel):
    prompt: str


@app.post("/agents/concept-analysis", response_model=ConceptAnalysis)
def concept_analysis(
    request: ConceptRequest, user: AuthenticatedUser = AUTHENTICATED
):
    """Break a topic/question down into a structured concept map.

    Single-agent debug route — exercises the Concept Analysis Agent in
    isolation. Real learner-facing requests should go through /learn.
    """
    try:
        return analyze_concept(request.prompt)
    except Exception as exc:
        raise failed("concept_analysis", exc) from exc


class LearnRequest(BaseModel):
    """What the learner wants to understand, in their own words.

    There is deliberately no learner_id here any more. It used to be
    one, generated by the browser and sent in the body, which meant the
    caller chose whose progress a request read and wrote. Identity now
    comes from the verified token and nowhere else, so the field is not
    ignored — it does not exist, and a request that sends one is sending
    something this model will not read.
    """

    prompt: str


@app.post("/learn", response_model=LearningSession)
def learn(request: LearnRequest, user: AuthenticatedUser = AUTHENTICATED):
    """Teach a concept and ask about it: analyze, plan, visualize, assess.

    main.py doesn't know or care how many agents that takes — it just calls
    the orchestrator, with the identity the token proved.
    """
    try:
        return build_learning_session(user.learner_id, request.prompt)
    except Exception as exc:
        raise failed("learn", exc) from exc


class RespondRequest(BaseModel):
    """A whole completed assessment, plus the session context it belongs to.

    The client passes back what /learn already gave it, which is what lets
    the request itself stay stateless for everything that is safe to send.
    The assessment is the exception: its answer key never went to the
    browser, so the submission names it by handle and the server looks it
    up — against the authenticated user, never against an id in the body.

    One request is one attempt. Every question is answered here and
    submitted together, so the learner model records a single attempt
    rather than one per question.
    """

    concept: ConceptAnalysis
    plan: LearningPlan
    visual_explanation: VisualExplanation
    submission: AssessmentSubmission


@app.post("/learn/respond", response_model=AdaptationOutcome)
def respond(request: RespondRequest, user: AuthenticatedUser = AUTHENTICATED):
    """Mark the assessment, decide what changes, and update their profile.

    Whose profile is not the request's to say. The assessment handle is
    looked up against the authenticated user, so a handle belonging to
    somebody else is refused with the same answer as one that never
    existed — and the mastery this moves is always the mastery of the
    person holding the token.
    """
    try:
        return process_assessment_submission(
            user.learner_id,
            request.concept,
            request.plan,
            request.visual_explanation,
            request.submission,
        )
    except UnknownAssessment as exc:
        # The handle is the client's to get right, and the usual cause is
        # a server restart rather than a bug — 404 rather than 500 so the
        # frontend can tell the learner to start the lesson again.
        #
        # This detail IS returned, unlike the 500s above, because
        # UnknownAssessment carries one fixed learner-safe sentence and
        # says the same thing whether the handle never existed or
        # belongs to somebody else.
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise failed("respond", exc) from exc


class ExplanationRequest(BaseModel):
    concept: ConceptAnalysis


@app.post("/agents/concept-explanation", response_model=ConceptExplanation)
def concept_explanation(
    request: ExplanationRequest, user: AuthenticatedUser = AUTHENTICATED
):
    """Debug route: write the structured explanation for one concept.

    Unpersonalized — no learner context is passed, so this is the plain
    explanation rather than the one /learn produces for a given learner.
    """
    try:
        return create_concept_explanation(request.concept)
    except Exception as exc:
        raise failed("concept_explanation", exc) from exc


class AssessmentRequest(BaseModel):
    """Shaped to match a /learn response, so its output can be piped straight in."""

    concept: ConceptAnalysis
    plan: LearningPlan
    visual_explanation: VisualExplanation
    explanation: ConceptExplanation | None = None


@app.post("/agents/assessment", response_model=Assessment)
def assessment(
    request: AssessmentRequest, user: AuthenticatedUser = AUTHENTICATED
):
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
        raise failed("assessment", exc) from exc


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
def evaluate(
    request: EvaluateAssessmentRequest, user: AuthenticatedUser = AUTHENTICATED
):
    """Stage 2 debug route: mark a completed set and read what it shows."""
    try:
        submission = AssessmentSubmission(
            assessment_id="debug", answers=request.answers
        )
        review = grade_submission(request.assessment, submission)
        return evaluate_assessment(request.concept, review)
    except Exception as exc:
        raise failed("evaluate", exc) from exc


class AdaptationRequest(BaseModel):
    concept: ConceptAnalysis
    plan: LearningPlan
    visual_explanation: VisualExplanation
    result: AssessmentResult


@app.post("/agents/adaptation", response_model=AdaptationDecision)
def adaptation(
    request: AdaptationRequest, user: AuthenticatedUser = AUTHENTICATED
):
    """Debug route: decide what Mentor should change based on performance."""
    try:
        return decide_adaptation(
            request.concept,
            request.plan,
            request.visual_explanation,
            request.result,
        )
    except Exception as exc:
        raise failed("adaptation", exc) from exc