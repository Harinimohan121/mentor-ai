"""Does a lesson request answer at once, and tell the truth while it waits?

/learn used to hold the request open for the whole of a five-call
pipeline — forty seconds on a good day — so the learner had nothing to
look at until everything was done. POST /learn/jobs answers straight
away with a handle, and every poll says which stage the pipeline has
actually reached.

The builders here are stubs gated on events the test releases by hand,
so "the request returned while the lesson was still being written" is a
fact the test arranges rather than a race it hopes to win.
"""

import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import authenticated  # noqa: E402
import test_reliability as harness  # noqa: E402
from app.orchestration import orchestrator  # noqa: E402
from app.orchestration.orchestrator import LEARNING_STAGES  # noqa: E402
from app.services import assessment_store, learning_jobs  # noqa: E402
from app.services.learning_jobs import (  # noqa: E402
    JobFailure,
    LearningCancelled,
    LearningJobs,
)
from app.services.llm_errors import LLMFailure  # noqa: E402

ME = authenticated.TEST_USER_ID
SOMEONE_ELSE = authenticated.OTHER_USER_ID


def session_stub():
    """A real LearningSession, built by the real orchestrator over stubs."""
    harness.install_stubs()
    return orchestrator.build_learning_session(ME, "Explain it")


def describe(exc):
    return JobFailure(code="INTERNAL", message="Something went wrong.", retryable=True)


class Gate:
    """A builder that walks the stages only when the test says so."""

    def __init__(self, fail_with=None):
        self.release = threading.Event()
        self.at_stage = {name: threading.Event() for name in LEARNING_STAGES}
        self.calls = 0
        self.fail_with = fail_with
        self.result = session_stub()

    def __call__(self, owner, prompt, on_stage):
        self.calls += 1
        for name in LEARNING_STAGES:
            on_stage(name)
            self.at_stage[name].set()
            if name == "analyzing":
                # Park in the first stage until released, the way a real
                # job spends most of its life waiting on a model.
                assert self.release.wait(10), "the test never released the job"
        if self.fail_with is not None:
            raise self.fail_with
        return self.result


def settle(runner, job_id):
    runner.wait(job_id)


# --------------------------------------------------------------------------
# answering at once
# --------------------------------------------------------------------------

def test_submitting_returns_before_the_lesson_is_written():
    runner = LearningJobs()
    gate = Gate()
    started = time.perf_counter()
    view = runner.submit(ME, "binary search", gate, describe)
    took = time.perf_counter() - started

    assert view.status in ("queued", "working")
    assert view.session is None, "a lesson was handed out before it existed"
    assert took < 1.0, f"submitting took {took:.2f}s"

    gate.release.set()
    settle(runner, view.job_id)
    assert runner.get(ME, view.job_id).status == "ready"


def test_a_poll_reports_the_stage_actually_reached():
    runner = LearningJobs()
    gate = Gate()
    view = runner.submit(ME, "binary search", gate, describe)
    assert gate.at_stage["analyzing"].wait(5)

    polled = runner.get(ME, view.job_id)
    assert polled.status == "working"
    assert polled.stage == "analyzing"
    assert polled.stages_completed == [], "a stage was claimed before it finished"

    gate.release.set()
    settle(runner, view.job_id)


def test_a_ready_job_carries_the_whole_session_and_every_stage():
    runner = LearningJobs()
    gate = Gate()
    gate.release.set()
    view = runner.submit(ME, "binary search", gate, describe)
    settle(runner, view.job_id)

    done = runner.get(ME, view.job_id)
    assert done.status == "ready"
    assert done.session is not None
    assert done.session.assessment.questions, "the assessment is missing"
    assert done.stages_completed == list(LEARNING_STAGES)
    assert done.stage is None


def test_a_failure_is_reported_in_the_failure_contract():
    runner = LearningJobs()
    gate = Gate(fail_with=LLMFailure("temporary", "timed out", 504))
    gate.release.set()

    def contract(exc):
        assert isinstance(exc, LLMFailure)
        return JobFailure(code="UPSTREAM_TEMPORARY", message="try again", retryable=True)

    view = runner.submit(ME, "binary search", gate, contract)
    settle(runner, view.job_id)

    failed = runner.get(ME, view.job_id)
    assert failed.status == "failed"
    assert failed.session is None
    assert failed.failure.code == "UPSTREAM_TEMPORARY"
    assert failed.failure.retryable is True


# --------------------------------------------------------------------------
# not doing the same work twice, and not doing abandoned work
# --------------------------------------------------------------------------

def test_the_same_request_twice_is_one_job():
    runner = LearningJobs()
    gate = Gate()
    first = runner.submit(ME, "binary search", gate, describe)
    second = runner.submit(ME, "binary search", gate, describe)

    assert first.job_id == second.job_id, "a double click started a second pipeline"
    gate.release.set()
    settle(runner, first.job_id)
    assert gate.calls == 1


def test_a_new_request_supersedes_the_old_one():
    runner = LearningJobs()
    old_gate, new_gate = Gate(), Gate()
    old = runner.submit(ME, "binary search", old_gate, describe)
    assert old_gate.at_stage["analyzing"].wait(5)

    new = runner.submit(ME, "heaps", new_gate, describe)
    assert new.job_id != old.job_id

    old_gate.release.set()
    new_gate.release.set()
    settle(runner, old.job_id)
    settle(runner, new.job_id)

    assert runner.get(ME, old.job_id).status == "cancelled"
    assert runner.get(ME, old.job_id).session is None
    assert runner.get(ME, new.job_id).status == "ready"


def test_another_learners_request_does_not_supersede_mine():
    runner = LearningJobs()
    mine, theirs = Gate(), Gate()
    a = runner.submit(ME, "binary search", mine, describe)
    b = runner.submit(SOMEONE_ELSE, "heaps", theirs, describe)
    mine.release.set()
    theirs.release.set()
    settle(runner, a.job_id)
    settle(runner, b.job_id)
    assert runner.get(ME, a.job_id).status == "ready"


def test_cancelling_stops_at_the_next_stage_boundary():
    runner = LearningJobs()
    gate = Gate()
    view = runner.submit(ME, "binary search", gate, describe)
    assert gate.at_stage["analyzing"].wait(5)

    runner.cancel(ME, view.job_id)
    gate.release.set()
    settle(runner, view.job_id)

    stopped = runner.get(ME, view.job_id)
    assert stopped.status == "cancelled"
    assert not gate.at_stage["explaining"].is_set(), (
        "the pipeline carried on to the next model call after being cancelled")


def test_a_lesson_cancelled_midway_stores_no_assessment_and_no_video():
    """Stopped before 'finishing', nothing is left half-recorded."""
    harness.install_stubs()
    requested = []
    from app.models.video import LessonVideo

    def _video(lesson, learner_id=None):
        requested.append(1)
        return LessonVideo(job_id="stub", status="queued")

    orchestrator.request_lesson_video = _video
    assert isinstance(assessment_store.store, assessment_store.InMemoryAssessmentStore)
    # Proof the count below can move: a completed lesson does store one.
    orchestrator.build_learning_session(ME, "Explain it")
    stored_before = len(assessment_store.store._held)
    assert stored_before > 0
    requested.clear()

    calls = {"n": 0}

    def on_stage(name):
        calls["n"] += 1
        if name == "assessing":
            raise LearningCancelled(name)

    try:
        orchestrator.build_learning_session(ME, "Explain it", on_stage=on_stage)
    except LearningCancelled:
        pass
    else:
        raise AssertionError("cancellation did not stop the pipeline")

    assert requested == [], "a video job was requested for an abandoned lesson"
    stored_after = len(assessment_store.store._held)
    assert stored_after == stored_before, "an assessment was stored"


def test_cancelling_a_finished_job_changes_nothing():
    runner = LearningJobs()
    gate = Gate()
    gate.release.set()
    view = runner.submit(ME, "binary search", gate, describe)
    settle(runner, view.job_id)
    assert runner.cancel(ME, view.job_id).status == "ready"


# --------------------------------------------------------------------------
# whose job it is
# --------------------------------------------------------------------------

def test_a_job_is_invisible_to_another_learner():
    runner = LearningJobs()
    gate = Gate()
    gate.release.set()
    view = runner.submit(ME, "binary search", gate, describe)
    settle(runner, view.job_id)

    assert runner.get(SOMEONE_ELSE, view.job_id) is None
    assert runner.cancel(SOMEONE_ELSE, view.job_id) is None
    assert runner.get(ME, view.job_id) is not None


def test_job_ids_are_unguessable_and_distinct():
    runner = LearningJobs()
    ids = set()
    for n in range(20):
        gate = Gate()
        gate.release.set()
        ids.add(runner.submit(f"{ME[:-2]}{n:02d}", "x", gate, describe).job_id)
    assert len(ids) == 20
    assert all(len(i) == 32 for i in ids)


def test_the_stages_are_the_pipelines_own_order():
    seen = []
    harness.install_stubs()
    orchestrator.build_learning_session(ME, "Explain it", on_stage=seen.append)
    assert tuple(seen) == LEARNING_STAGES


def test_the_synchronous_route_is_unchanged():
    """/learn still returns a whole session in one request."""
    harness.install_stubs()
    client = authenticated.sign_in()
    try:
        response = client.post("/learn", json={"prompt": "binary search"})
        assert response.status_code == 200
        assert response.json()["assessment"]["questions"]
    finally:
        authenticated.sign_out()


# --------------------------------------------------------------------------
# over HTTP
# --------------------------------------------------------------------------

def http_client():
    harness.install_stubs()
    runner = learning_jobs.use_jobs(LearningJobs())
    return authenticated.sign_in(), runner


def test_http_submit_answers_202_with_a_handle():
    client, previous = http_client()
    try:
        response = client.post("/learn/jobs", json={"prompt": "binary search"})
        assert response.status_code == 202
        body = response.json()
        assert body["status"] in ("queued", "working", "ready")
        assert len(body["job_id"]) == 32
        learning_jobs.jobs.wait(body["job_id"])

        polled = client.get(f"/learn/jobs/{body['job_id']}").json()
        assert polled["status"] == "ready"
        assert polled["session"]["concept"]["concept"]
    finally:
        authenticated.sign_out()
        learning_jobs.use_jobs(previous)


def test_http_poll_refuses_another_learners_job():
    client, previous = http_client()
    try:
        job_id = client.post("/learn/jobs", json={"prompt": "x"}).json()["job_id"]
        learning_jobs.jobs.wait(job_id)

        stranger = authenticated.sign_in(authenticated.user(SOMEONE_ELSE))
        assert stranger.get(f"/learn/jobs/{job_id}").status_code == 404
        assert stranger.post(f"/learn/jobs/{job_id}/cancel").status_code == 404
    finally:
        authenticated.sign_out()
        learning_jobs.use_jobs(previous)


def test_http_unknown_job_is_404():
    client, previous = http_client()
    try:
        assert client.get("/learn/jobs/" + "0" * 32).status_code == 404
    finally:
        authenticated.sign_out()
        learning_jobs.use_jobs(previous)


def test_http_job_routes_need_a_session():
    authenticated.sign_out()
    from fastapi.testclient import TestClient

    import main

    client = TestClient(main.app)
    assert client.post("/learn/jobs", json={"prompt": "x"}).status_code == 401
    assert client.get("/learn/jobs/" + "0" * 32).status_code == 401
    assert client.post("/learn/jobs/" + "0" * 32 + "/cancel").status_code == 401


def test_http_a_failing_lesson_is_described_not_leaked():
    client, previous = http_client()

    def boom(*args, **kwargs):
        raise LLMFailure("quota", "RESOURCE_EXHAUSTED secret-ish payload", 429)

    orchestrator.create_assessment = boom
    try:
        job_id = client.post("/learn/jobs", json={"prompt": "x"}).json()["job_id"]
        learning_jobs.jobs.wait(job_id)
        body = client.get(f"/learn/jobs/{job_id}").json()
        assert body["status"] == "failed"
        assert body["failure"]["code"] == "UPSTREAM_QUOTA"
        assert body["failure"]["retryable"] is False
        assert "RESOURCE_EXHAUSTED" not in str(body), "the provider's text leaked"
    finally:
        authenticated.sign_out()
        learning_jobs.use_jobs(previous)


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
