"""The profile page's data: whose it is, where it comes from, what it means.

GET /profile reads the learner model — the same store the adaptive loop
writes — and nothing else. These run against the in-memory store; the
same questions are asked of PostgreSQL in test_persistence.py.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import authenticated  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from app.models.learning import (  # noqa: E402
    AdaptationDecision,
    AssessmentResult,
    ConceptAnalysis,
)
from app.services import learner_model  # noqa: E402

ME = authenticated.TEST_USER_ID
SOMEONE_ELSE = authenticated.OTHER_USER_ID


def concept(name):
    return ConceptAnalysis(
        concept=name, difficulty="beginner", prerequisites=[],
        subtopics=["x"], learning_objective=f"Explain {name}.",
    )


def attempt(learner_id, name, score, misconceptions=()):
    learner_model.update_learner_from_result(
        learner_id=learner_id,
        concept=concept(name),
        assessment_result=AssessmentResult(
            score=score,
            understanding="partial",
            misconceptions=list(misconceptions),
            feedback="Feedback on this attempt.",
        ),
        adaptation_decision=AdaptationDecision(
            action="move_to_next", reason="Because of how the attempt went.", difficulty="beginner", target_misconception=None, new_explanation_style=None,
        ),
    )


def fetch(as_user=ME):
    client = authenticated.sign_in(authenticated.user(as_user))
    try:
        return client.get("/profile")
    finally:
        authenticated.sign_out()


def fresh():
    learner_model.use_store(learner_model.InMemoryLearnerStore())


def test_a_new_learner_has_an_empty_profile_not_zeros():
    fresh()
    response = fetch()
    assert response.status_code == 200
    body = response.json()
    assert body["concepts"] == [], "progress was manufactured for a new learner"
    assert body["total_attempts"] == 0


def test_looking_at_a_profile_creates_nothing():
    fresh()
    fetch()
    assert learner_model.store.load(ME) is None, "reading a profile wrote one"


def test_each_studied_concept_is_listed_with_its_stored_mastery():
    fresh()
    attempt(ME, "Binary Search", 0.75)
    attempt(ME, "Stacks", 0.4)

    body = fetch().json()
    by_name = {c["concept"]: c for c in body["concepts"]}
    assert set(by_name) == {"Binary Search", "Stacks"}
    assert by_name["Binary Search"]["mastery_score"] == 0.75
    assert by_name["Stacks"]["mastery_score"] == 0.4
    assert by_name["Binary Search"]["attempts"] == 1
    assert body["total_attempts"] == 2


def test_the_value_is_the_learner_models_blend_not_the_last_score():
    """0.6 x current + 0.4 x previous, exactly as the learner model stores it."""
    fresh()
    attempt(ME, "Binary Search", 0.5)
    attempt(ME, "Binary Search", 1.0)

    stored = learner_model.store.load(ME).concept_progress["binary_search"]
    listed = fetch().json()["concepts"][0]
    assert listed["mastery_score"] == stored.mastery_score == 0.8
    assert listed["attempts"] == 2


def test_the_most_recently_practised_concept_comes_first():
    fresh()
    attempt(ME, "Binary Search", 0.5)
    attempt(ME, "Heaps", 0.5)
    attempt(ME, "Binary Search", 0.9)

    names = [c["concept"] for c in fetch().json()["concepts"]]
    assert names == ["Binary Search", "Heaps"]


def test_active_misconceptions_are_counted():
    fresh()
    attempt(ME, "Binary Search", 0.3, misconceptions=["Thinks the list need not be sorted"])
    listed = fetch().json()["concepts"][0]
    assert listed["active_misconceptions"] == 1


def test_one_learner_never_sees_another_learners_progress():
    fresh()
    attempt(SOMEONE_ELSE, "Graphs", 0.9)
    attempt(ME, "Queues", 0.6)

    mine = [c["concept"] for c in fetch(ME).json()["concepts"]]
    theirs = [c["concept"] for c in fetch(SOMEONE_ELSE).json()["concepts"]]
    assert mine == ["Queues"]
    assert theirs == ["Graphs"]


def test_the_profile_needs_a_session():
    authenticated.sign_out()
    assert TestClient(main.app).get("/profile").status_code == 401


def test_there_is_no_way_to_name_another_learner():
    """No query parameter, body or path segment chooses whose profile."""
    fresh()
    attempt(SOMEONE_ELSE, "Graphs", 0.9)
    client = authenticated.sign_in(authenticated.user(ME))
    try:
        for url in (f"/profile?user_id={SOMEONE_ELSE}",
                    f"/profile?learner_id={SOMEONE_ELSE}"):
            assert client.get(url).json()["concepts"] == [], url
        assert client.get(f"/profile/{SOMEONE_ELSE}").status_code == 404
    finally:
        authenticated.sign_out()


def test_nothing_internal_is_in_the_response():
    fresh()
    attempt(ME, "Binary Search", 0.5)
    body = fetch().json()
    assert set(body) == {"email", "current_level", "total_attempts", "concepts"}
    assert ME not in str(body), "the internal user id was returned"
    assert set(body["concepts"][0]) == {
        "concept_id", "concept", "mastery_score", "attempts", "active_misconceptions",
    }


def test_the_email_is_the_tokens():
    fresh()
    assert fetch().json()["email"] == "learner@example.test"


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
