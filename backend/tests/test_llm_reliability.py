"""When Gemini does not answer, or answers with nonsense.

Mentor depends on one external model it does not control, and during
live validation that model returned 504 DEADLINE_EXCEEDED on three
consecutive lesson requests. These tests are about what Mentor does
then: which kind of failure it names, what it tells the learner, and —
the part that matters most — what it leaves behind.

Nothing here calls Gemini. Failures are injected as the real SDK
exception types, constructed exactly as the SDK constructs them, so the
classification is tested against what the provider actually raises
rather than against a guess.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402
from google.genai import errors  # noqa: E402

import main  # noqa: E402
import test_reliability as harness  # noqa: E402
from app.models.learning import (  # noqa: E402
    AssessmentSubmission,
    SubmittedAnswer,
    VisualLessonInvalid,
)
from app.orchestration import orchestrator  # noqa: E402
from app.services import assessment_store, gemini, learner_model  # noqa: E402
from app.services.llm_errors import LLMFailure, classify  # noqa: E402

LEARNER = "L001"


def deadline_exceeded():
    """The exact failure seen in live validation."""
    return errors.ServerError(504, {"error": {
        "code": 504,
        "message": "Deadline expired before operation could complete.",
        "status": "DEADLINE_EXCEEDED",
    }})


def overloaded():
    return errors.ServerError(503, {"error": {
        "code": 503, "message": "The model is overloaded.", "status": "UNAVAILABLE",
    }})


def quota_exhausted():
    return errors.ClientError(429, {"error": {
        "code": 429,
        "message": "Quota exceeded for metric: generate_content_free_tier_requests",
        "status": "RESOURCE_EXHAUSTED",
    }})


def bad_key():
    return errors.ClientError(400, {"error": {
        "code": 400, "message": "API key not valid. Please pass a valid API key.",
        "status": "INVALID_ARGUMENT",
    }})


def missing_model():
    return errors.ClientError(404, {"error": {
        "code": 404, "message": "models/gemini-9 is not found", "status": "NOT_FOUND",
    }})


def raises(exc):
    def run(*args, **kwargs):
        raise exc
    return run


# --------------------------------------------------------------------------
# classification
# --------------------------------------------------------------------------

def test_the_live_504_is_a_temporary_failure():
    failure = classify(deadline_exceeded())
    assert failure is not None
    assert failure.kind == "temporary"
    assert failure.status == 504


def test_an_overloaded_model_is_temporary():
    assert classify(overloaded()).kind == "temporary"


def test_a_client_side_timeout_is_temporary():
    """The client's own 60-second timeout surfaces from httpx."""
    assert classify(httpx.ReadTimeout("read timed out")).kind == "temporary"
    assert classify(httpx.ConnectError("refused")).kind == "temporary"
    assert classify(TimeoutError()).kind == "temporary"


def test_an_exhausted_quota_is_its_own_kind():
    """Not "temporary": telling the learner to retry would make it worse."""
    failure = classify(quota_exhausted())
    assert failure.kind == "quota"
    assert failure.status == 429


def test_a_rejected_key_or_model_is_configuration():
    assert classify(bad_key()).kind == "configuration"
    assert classify(missing_model()).kind == "configuration"
    assert classify(errors.ClientError(403, {"error": {
        "code": 403, "message": "permission denied", "status": "PERMISSION_DENIED",
    }})).kind == "configuration"


def test_an_unrecognised_exception_is_not_blamed_on_the_model():
    """A bug must not be disguised as "the AI service is busy"."""
    assert classify(KeyError("oops")) is None
    assert classify(ValueError("a programming mistake")) is None
    assert classify(AssertionError("guard")) is None


# --------------------------------------------------------------------------
# the Gemini boundary
# --------------------------------------------------------------------------

class _FakeModels:
    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = 0

    def generate_content(self, **kwargs):
        self.calls += 1
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


class _FakeClient:
    def __init__(self, outcome):
        self.models = _FakeModels(outcome)


def with_client(outcome, body):
    """Run `body` with get_client returning a fake that yields `outcome`."""
    fake = _FakeClient(outcome)
    previous = gemini.get_client
    gemini.get_client = lambda: fake
    try:
        body()
    finally:
        gemini.get_client = previous
    return fake


def expect_failure(call, kind):
    try:
        call()
    except LLMFailure as failure:
        assert failure.kind == kind, (failure.kind, kind)
        return failure
    raise AssertionError(f"expected an LLMFailure of kind {kind!r}")


def test_a_provider_timeout_leaves_the_boundary_classified():
    from app.models.learning import ConceptAnalysis

    fake = with_client(deadline_exceeded(), lambda: expect_failure(
        lambda: gemini.generate_structured("teach me", ConceptAnalysis),
        "temporary",
    ))
    # One call from Mentor's side. The SDK's own retries happen inside
    # the client and are not multiplied by anything up here.
    assert fake.models.calls == 1


def test_the_boundary_adds_no_retry_of_its_own():
    with_client(overloaded(), lambda: None)
    fake = _FakeClient(overloaded())
    previous = gemini.get_client
    gemini.get_client = lambda: fake
    try:
        expect_failure(lambda: gemini.generate_reply("hello"), "temporary")
    finally:
        gemini.get_client = previous
    assert fake.models.calls == 1, "Mentor retried on top of the SDK"


def test_the_sdk_retry_policy_is_preserved():
    """429 and 503, four attempts, bounded backoff — and 504 still absent.

    504 was re-examined, not forgotten: it arrives after the provider has
    spent its whole deadline, so an automatic retry doubles a sixty-second
    wait inside a request that makes five such calls in sequence.
    """
    options = gemini.RETRY_OPTIONS
    assert options.http_status_codes == [429, 503]
    assert options.attempts == 4
    assert options.max_delay == 8.0
    assert 504 not in options.http_status_codes


def test_empty_structured_output_is_invalid_output_not_invented_content():
    from app.models.learning import ConceptAnalysis

    class Response:
        parsed = None
        text = ""

    with_client(Response(), lambda: expect_failure(
        lambda: gemini.generate_structured("teach me", ConceptAnalysis),
        "invalid_output",
    ))


def test_a_missing_key_is_a_configuration_failure():
    from no_gemini import _real_get_client

    previous_key = gemini.settings.gemini_api_key
    previous_client, previous_get = gemini._client, gemini.get_client
    gemini.settings.gemini_api_key = ""
    gemini._client = None
    # The real get_client, which validates the key before it would ever
    # build a client — so with the key blank nothing reaches the network.
    gemini.get_client = _real_get_client
    try:
        expect_failure(lambda: gemini.generate_reply("hello"), "configuration")
    finally:
        gemini.settings.gemini_api_key = previous_key
        gemini._client, gemini.get_client = previous_client, previous_get


def test_the_test_guard_still_wins_over_classification():
    """A real call from a test must still fail loudly, not look like a timeout."""
    from no_gemini import RealGeminiCallForbidden

    try:
        gemini.generate_reply("hello")
    except RealGeminiCallForbidden:
        pass
    else:
        raise AssertionError("the guard was classified away")


# --------------------------------------------------------------------------
# the API contract
# --------------------------------------------------------------------------

def post_learn_failing_with(exc):
    from authenticated import sign_in

    original = main.build_learning_session
    main.build_learning_session = raises(exc)
    try:
        return sign_in().post("/learn", json={"prompt": "binary search"})
    finally:
        main.build_learning_session = original


def test_a_timeout_reaches_the_client_as_a_retryable_temporary_failure():
    response = post_learn_failing_with(LLMFailure("temporary", "x", 504))
    assert response.status_code == 503
    assert response.json()["detail"] == {
        "code": "UPSTREAM_TEMPORARY",
        "message": main.FAILURES["UPSTREAM_TEMPORARY"][1],
        "retryable": True,
    }


def test_a_raw_sdk_timeout_is_classified_on_the_way_out():
    """Not only LLMFailure: the provider's own exception maps too."""
    response = post_learn_failing_with(deadline_exceeded())
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "UPSTREAM_TEMPORARY"


def test_quota_is_not_offered_as_something_to_retry():
    response = post_learn_failing_with(quota_exhausted())
    detail = response.json()["detail"]
    assert response.status_code == 503
    assert detail["code"] == "UPSTREAM_QUOTA"
    assert detail["retryable"] is False
    assert "later" in detail["message"]


def test_configuration_is_not_offered_as_something_to_retry():
    response = post_learn_failing_with(bad_key())
    detail = response.json()["detail"]
    assert response.status_code == 500
    assert detail["code"] == "CONFIGURATION"
    assert detail["retryable"] is False


def test_a_broken_lesson_is_invalid_output_and_retryable():
    response = post_learn_failing_with(VisualLessonInvalid("scene 2 has no elements"))
    detail = response.json()["detail"]
    assert response.status_code == 502
    assert detail["code"] == "UPSTREAM_INVALID_OUTPUT"
    assert detail["retryable"] is True


def test_an_unexpected_error_is_internal():
    response = post_learn_failing_with(KeyError("concept"))
    detail = response.json()["detail"]
    assert response.status_code == 500
    assert detail["code"] == "INTERNAL"


def test_no_failure_body_carries_the_provider_or_the_inside():
    """Provider payloads, keys and paths stay in the log."""
    hostile = errors.ServerError(504, {"error": {
        "code": 504,
        "message": "Deadline expired. key=AIzaSyFAKEKEY12345 path=C:\\\\srv\\\\app.py",
        "status": "DEADLINE_EXCEEDED",
    }})
    for exc in (hostile, quota_exhausted(), bad_key(), KeyError("secret-name")):
        body = post_learn_failing_with(exc).text
        for leak in ("DEADLINE_EXCEEDED", "RESOURCE_EXHAUSTED", "AIzaSy",
                     "INVALID_ARGUMENT", "Traceback", "C:\\\\", "secret-name",
                     "ServerError", "ClientError", "generate_content"):
            assert leak not in body, f"{type(exc).__name__} leaked {leak!r}"


def test_every_failure_code_is_in_the_contract():
    assert set(main.FAILURES) == {
        "UPSTREAM_TEMPORARY", "UPSTREAM_QUOTA", "UPSTREAM_INVALID_OUTPUT",
        "CONFIGURATION", "INVALID_REQUEST", "INTERNAL",
    }
    for code, (status, message, _) in main.FAILURES.items():
        assert 400 <= status < 600, code
        assert message and len(message) < 140, code


# --------------------------------------------------------------------------
# what a failed /learn leaves behind
# --------------------------------------------------------------------------

def learn_with_failure_at(step: str):
    """Run /learn's orchestration with one agent failing, and report."""
    harness.install_stubs()
    failing = LLMFailure("temporary", "the model did not answer in time", 504)
    setattr(orchestrator, step, raises(failing))
    try:
        orchestrator.build_learning_session(LEARNER, "binary search")
    except LLMFailure:
        pass
    else:
        raise AssertionError(f"{step} failing did not fail /learn")


def stored_assessments() -> int:
    store = assessment_store.store
    return len(getattr(store, "_held", {}))


def test_a_failed_learn_creates_no_video_job_at_any_step():
    """The defect this phase found: the video used to start too early.

    The render was requested as soon as the lesson was written, before
    the assessment was generated. An assessment call that timed out left
    a render running for a lesson nobody would see, under a job id
    handed to no one.
    """
    for step in ("analyze_concept", "create_concept_explanation",
                 "create_learning_plan", "create_visual_lesson",
                 "create_assessment"):
        learn_with_failure_at(step)
        assert harness.captured.get("video_calls", 0) == 0, (
            f"a video job was requested although {step} failed")


def test_a_failed_learn_stores_no_assessment():
    for step in ("analyze_concept", "create_visual_lesson", "create_assessment"):
        learn_with_failure_at(step)
        assert stored_assessments() == 0, f"{step} failing left an assessment"


def test_a_failed_learn_records_no_learning():
    """At most an empty profile — asking to be taught is not evidence."""
    learn_with_failure_at("create_assessment")
    profile = learner_model.get_or_create_learner(LEARNER)

    assert profile.concept_progress == {}
    assert profile.learning_history == []
    assert profile.current_level == "beginner"


def test_a_successful_learn_still_requests_exactly_one_video():
    harness.install_stubs()
    session = orchestrator.build_learning_session(LEARNER, "binary search")

    assert harness.captured.get("video_calls") == 1
    assert session.video is not None
    assert session.assessment.questions
    assert stored_assessments() == 1


def test_the_video_is_requested_after_the_assessment_is_stored():
    harness.install_stubs()
    order: list[str] = []

    real_store = orchestrator.store_assessment
    real_video = orchestrator.request_lesson_video

    def store(*args, **kwargs):
        order.append("assessment")
        return real_store(*args, **kwargs)

    def video(*args, **kwargs):
        order.append("video")
        return real_video(*args, **kwargs)

    orchestrator.store_assessment = store
    orchestrator.request_lesson_video = video
    try:
        orchestrator.build_learning_session(LEARNER, "binary search")
    finally:
        orchestrator.store_assessment = real_store

    assert order == ["assessment", "video"], order


def test_retrying_a_failed_learn_is_an_ordinary_new_request():
    learn_with_failure_at("create_assessment")
    harness.install_stubs()
    session = orchestrator.build_learning_session(LEARNER, "binary search")

    assert stored_assessments() == 1, "the failed attempt left something behind"
    assert harness.captured.get("video_calls") == 1
    assert session.assessment.assessment_id


# --------------------------------------------------------------------------
# what a failed submission leaves behind
# --------------------------------------------------------------------------

def answer_all(session):
    return AssessmentSubmission(
        assessment_id=session.assessment.assessment_id,
        answers=[SubmittedAnswer(number=q.number, selected_option_id="A")
                 for q in session.assessment.questions],
    )


def test_a_grader_timeout_records_no_attempt_and_can_be_retried():
    """The grade and the decision come BEFORE the commit.

    So a model failure there leaves the learner exactly as they were, and
    submitting again is a first submission rather than a replay.
    """
    harness.install_stubs()
    session = orchestrator.build_learning_session(LEARNER, "binary search")
    submission = answer_all(session)

    grader = orchestrator.evaluate_assessment
    orchestrator.evaluate_assessment = raises(
        LLMFailure("temporary", "the model did not answer in time", 504))
    try:
        orchestrator.process_assessment_submission(
            LEARNER, session.concept, session.plan,
            session.visual_explanation, submission,
        )
    except LLMFailure:
        pass
    else:
        raise AssertionError("a grader timeout did not fail the submission")
    finally:
        orchestrator.evaluate_assessment = grader

    assert learner_model.get_or_create_learner(LEARNER).concept_progress == {}
    assert assessment_store.recorded_submission(
        LEARNER, session.concept.concept_id, submission.assessment_id) is None

    outcome = orchestrator.process_assessment_submission(
        LEARNER, session.concept, session.plan,
        session.visual_explanation, submission,
    )
    assert outcome.learner.concept_progress[session.concept.concept_id].attempts == 1


def test_an_adaptation_that_breaks_its_rules_is_invalid_output():
    from app.agents.adaptation import AdaptationDecisionInvalid

    assert issubclass(AdaptationDecisionInvalid, ValueError)
    assert main.failure_code(AdaptationDecisionInvalid("x")) == "UPSTREAM_INVALID_OUTPUT"


def test_a_malformed_submission_is_the_clients_mistake_not_a_500():
    from app.models.learning import AssessmentSubmissionInvalid

    assert main.failure_code(AssessmentSubmissionInvalid("x")) == "INVALID_REQUEST"
    assert main.FAILURES["INVALID_REQUEST"][0] == 422


if __name__ == "__main__":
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
