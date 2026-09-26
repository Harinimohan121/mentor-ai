"""Whether a token is believed, and what happens when it is not.

Real signatures, no network. The suite mints its own EC key pair and
serves it as a JWKS document, so every check here exercises the actual
verification path — PyJWT, the real algorithms, the real claim rules —
without a Supabase project, a stored secret or an internet connection.

What is deliberately NOT tested here, because it is not this project's
code: signup, login, password handling, session refresh and token
issuance. Supabase Auth owns all of it. Mentor's half of the contract is
the half below — given a token somebody presents, decide whether to
believe it, and refuse in a way that tells a guesser nothing.
"""

import json
import os
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

import main
from app.auth import tokens
from app.auth.dependencies import get_current_user
from app.auth.tokens import (
    AuthenticatedUser,
    InvalidToken,
    bearer_token,
    verify_access_token,
)
from app.config import settings

# --------------------------------------------------------------------------
# a signing key of our own
# --------------------------------------------------------------------------

_private = ec.generate_private_key(ec.SECP256R1())
KID = "test-signing-key"
SUBJECT = str(uuid.uuid4())

# A second key, never published, for "signed by something else".
_impostor = ec.generate_private_key(ec.SECP256R1())


def _jwks() -> dict:
    """The public half, in the shape Supabase publishes it."""
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(_private.public_key()))
    jwk.update({"kid": KID, "use": "sig", "alg": "ES256"})
    return {"keys": [jwk]}


def install_keys() -> None:
    """Serve our key set instead of fetching one over the network."""
    tokens.keys.clear()
    tokens.keys._fetch = lambda: jwt.PyJWKSet.from_dict(_jwks())  # noqa: SLF001


def token(
    subject: str = SUBJECT,
    audience: str = "authenticated",
    expires_in: int = 3600,
    email: str = "learner@example.test",
    key=None,
    kid: str = KID,
    algorithm: str = "ES256",
    **extra,
) -> str:
    claims = {
        "sub": subject,
        "aud": audience,
        "exp": int(time.time()) + expires_in,
        "iat": int(time.time()),
        "email": email,
        "role": "authenticated",
        **extra,
    }
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(
        claims,
        key if key is not None else _private,
        algorithm=algorithm,
        headers={"kid": kid} if kid else None,
    )


def rejects(call, fragment: str = "") -> str:
    try:
        call()
    except InvalidToken as exc:
        assert fragment in str(exc), (fragment, str(exc))
        return str(exc)
    raise AssertionError(f"expected a rejection: {fragment or 'any'}")


# --------------------------------------------------------------------------
# the header
# --------------------------------------------------------------------------

def test_a_bearer_credential_is_extracted():
    assert bearer_token("Bearer abc.def.ghi") == "abc.def.ghi"
    assert bearer_token("bearer abc") == "abc"


def test_a_missing_header_is_refused():
    rejects(lambda: bearer_token(None), "no Authorization header")
    rejects(lambda: bearer_token(""), "no Authorization header")


def test_another_scheme_is_refused():
    """Basic and friends are credentials this code cannot verify."""
    rejects(lambda: bearer_token("Basic dXNlcjpwYXNz"), "not a Bearer")
    rejects(lambda: bearer_token("abc.def.ghi"), "not a Bearer")


def test_an_empty_bearer_credential_is_refused():
    # "Bearer" alone names the scheme and offers nothing to verify.
    rejects(lambda: bearer_token("Bearer"), "empty")
    rejects(lambda: bearer_token("Bearer "), "empty")
    rejects(lambda: bearer_token("Bearer    "), "empty")


# --------------------------------------------------------------------------
# the signature
# --------------------------------------------------------------------------

def test_a_valid_token_names_its_user():
    install_keys()
    user = verify_access_token(token())

    assert user.user_id == SUBJECT
    assert user.email == "learner@example.test"
    # The learner identity IS the auth identity. A second mapping would
    # be a second thing that can disagree.
    assert user.learner_id == user.user_id


def test_an_expired_token_is_refused():
    install_keys()
    rejects(lambda: verify_access_token(token(expires_in=-30)), "rejected")


def test_a_token_for_another_audience_is_refused():
    """An access token is for 'authenticated'; anything else is not one."""
    install_keys()
    rejects(lambda: verify_access_token(token(audience="some-other-service")))


def test_a_token_signed_by_something_else_is_refused():
    """The key is published; possession of it is what proves issuance."""
    install_keys()
    rejects(lambda: verify_access_token(token(key=_impostor)), "rejected")


def test_a_token_naming_an_unpublished_key_is_refused():
    install_keys()
    rejects(lambda: verify_access_token(token(kid="not-a-real-kid")),
            "no published signing key")


def test_an_unsigned_token_is_refused():
    """alg=none is the oldest JWT trap there is."""
    install_keys()
    unsigned = jwt.encode(
        {"sub": SUBJECT, "aud": "authenticated", "exp": int(time.time()) + 60},
        key="", algorithm="none",
    )
    rejects(lambda: verify_access_token(unsigned), "no signing algorithm")


def test_gibberish_is_refused():
    install_keys()
    rejects(lambda: verify_access_token("not-a-token"), "unreadable")
    rejects(lambda: verify_access_token(""), "no token presented")
    rejects(lambda: verify_access_token("   "), "no token presented")


def test_a_token_naming_no_user_is_refused():
    install_keys()
    rejects(lambda: verify_access_token(token(subject=None)), "rejected")


def test_a_subject_that_is_not_a_user_id_is_refused():
    """Every row is keyed by this value, so it has to be a real id.

    Something that merely looks like an identifier must not reach
    persistence and become a learner nobody can ever authenticate as.
    """
    install_keys()
    rejects(lambda: verify_access_token(token(subject="L001")),
            "not a user id")
    rejects(lambda: verify_access_token(token(subject="../../etc/passwd")),
            "not a user id")


# --------------------------------------------------------------------------
# the legacy symmetric arrangement
# --------------------------------------------------------------------------

def test_a_symmetric_token_is_refused_without_the_secret():
    """Unverifiable is refused, never decoded-and-believed."""
    install_keys()
    previous, settings.supabase_jwt_secret = settings.supabase_jwt_secret, ""
    try:
        hs = token(key="a-secret-this-server-does-not-have-at-all", algorithm="HS256", kid=None)
        rejects(lambda: verify_access_token(hs), "SUPABASE_JWT_SECRET")
    finally:
        settings.supabase_jwt_secret = previous


def test_a_symmetric_token_is_accepted_with_the_right_secret():
    install_keys()
    previous, settings.supabase_jwt_secret = settings.supabase_jwt_secret, "a-legacy-symmetric-secret-of-realistic-length"
    try:
        hs = token(key="a-legacy-symmetric-secret-of-realistic-length", algorithm="HS256", kid=None)
        assert verify_access_token(hs).user_id == SUBJECT

        wrong = token(key="a-different-secret-of-realistic-length-xx", algorithm="HS256", kid=None)
        rejects(lambda: verify_access_token(wrong), "rejected")
    finally:
        settings.supabase_jwt_secret = previous


# --------------------------------------------------------------------------
# key rotation
# --------------------------------------------------------------------------

def test_an_unknown_key_id_refetches_once():
    """Rotation should cost one fetch, not a restart."""
    install_keys()
    verify_access_token(token())  # warms the cache

    fetches = {"count": 0}
    original = tokens.keys._fetch  # noqa: SLF001

    def counting():
        fetches["count"] += 1
        return original()

    tokens.keys._fetch = counting  # noqa: SLF001
    try:
        # A kid the cache does not hold forces exactly one refetch, and
        # the token is still refused because the key really is unknown.
        rejects(lambda: verify_access_token(token(kid="rotated-in")))
        assert fetches["count"] == 1
    finally:
        tokens.keys._fetch = original  # noqa: SLF001


# --------------------------------------------------------------------------
# the routes
# --------------------------------------------------------------------------

def client() -> TestClient:
    main.app.dependency_overrides.pop(get_current_user, None)
    return TestClient(main.app)


def test_a_protected_route_refuses_a_request_with_no_header():
    assert client().post("/learn", json={"prompt": "teach me"}).status_code == 401


def test_a_protected_route_refuses_a_malformed_header():
    for header in ["", "Bearer", "Bearer ", "Basic abc", "abc.def.ghi"]:
        response = client().post(
            "/learn", json={"prompt": "x"},
            headers={"Authorization": header},
        )
        assert response.status_code == 401, (header, response.status_code)


def test_a_protected_route_refuses_an_invalid_token():
    install_keys()
    expired = token(expires_in=-1)
    response = client().post(
        "/learn", json={"prompt": "x"},
        headers={"Authorization": f"Bearer {expired}"},
    )
    assert response.status_code == 401


def test_a_refusal_says_nothing_about_why():
    """The reason is for the log. Told to a guesser it is a hint."""
    install_keys()
    web = client()
    no_header = web.post("/learn", json={"prompt": "x"})
    expired = web.post(
        "/learn", json={"prompt": "x"},
        headers={"Authorization": f"Bearer {token(expires_in=-1)}"},
    )
    forged = web.post(
        "/learn", json={"prompt": "x"},
        headers={"Authorization": f"Bearer {token(key=_impostor)}"},
    )

    assert no_header.json() == expired.json() == forged.json()
    assert no_header.json()["detail"] == "Not authenticated."


def test_a_refusal_invites_a_bearer_credential():
    assert client().get("/me").headers.get("WWW-Authenticate") == "Bearer"


def test_a_valid_token_reaches_the_route():
    install_keys()
    response = client().get(
        "/me", headers={"Authorization": f"Bearer {token()}"}
    )
    assert response.status_code == 200
    assert response.json() == {"user_id": SUBJECT, "email": "learner@example.test"}


def test_exactly_these_routes_are_public():
    """Read off the route table, so a new route cannot quietly be one.

    The root is public because checking that a service is alive should
    not need a credential. /videos is public because a <video> element
    cannot send one, and its names are unguessable digests of
    learner-independent content — a documented trade-off, not an
    oversight.
    """
    public = set()
    for route in main.app.routes:
        if not hasattr(route, "methods"):
            continue
        if route.path.startswith(("/docs", "/redoc", "/openapi")):
            continue
        if not hasattr(route, "dependant"):
            continue
        if get_current_user not in [d.call for d in route.dependant.dependencies]:
            public.add(route.path)

    assert public == {"/", "/videos/{filename}"}, public


def test_every_learning_route_is_protected():
    protected = set()
    for route in main.app.routes:
        if not hasattr(route, "methods") or not hasattr(route, "dependant"):
            continue
        if get_current_user in [d.call for d in route.dependant.dependencies]:
            protected.add(route.path)

    for path in ("/learn", "/learn/respond", "/video-jobs/{job_id}",
                 "/evaluation/lesson", "/me", "/chat"):
        assert path in protected, path


def test_the_health_check_needs_no_credential():
    assert client().get("/").status_code == 200


# --------------------------------------------------------------------------
# identity is never taken from the body
# --------------------------------------------------------------------------

def test_no_request_model_accepts_a_learner_id():
    """The browser cannot name whose progress a request touches.

    This used to be a field on both learning requests. Removing it is
    the whole of the identity change: there is nothing to ignore,
    because there is nothing to send.
    """
    for model in (main.LearnRequest, main.RespondRequest):
        assert "learner_id" not in model.model_fields, model.__name__
        assert "user_id" not in model.model_fields, model.__name__


def test_a_learner_id_in_the_body_is_not_read():
    """Sending one anyway changes nothing about who the request is for."""
    install_keys()
    seen = {}
    original = main.build_learning_session
    main.build_learning_session = lambda learner_id, prompt: seen.update(
        learner_id=learner_id) or (_ for _ in ()).throw(RuntimeError("stop"))
    try:
        client().post(
            "/learn",
            json={"prompt": "x", "learner_id": "somebody-else"},
            headers={"Authorization": f"Bearer {token()}"},
        )
    finally:
        main.build_learning_session = original

    assert seen["learner_id"] == SUBJECT, seen


def test_the_token_is_never_logged(capture_logs=None):
    """A credential in a log file is a credential."""
    import io
    import logging

    install_keys()
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    root = logging.getLogger()
    root.addHandler(handler)
    previous = root.level
    root.setLevel(logging.DEBUG)

    secret = token(expires_in=-1)
    try:
        client().post(
            "/learn", json={"prompt": "x"},
            headers={"Authorization": f"Bearer {secret}"},
        )
    finally:
        root.removeHandler(handler)
        root.setLevel(previous)

    written = stream.getvalue()
    assert secret not in written
    # Not even a recognisable chunk of it.
    assert secret[10:40] not in written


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
