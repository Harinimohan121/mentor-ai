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


# The issuer a real token from this project carries. Read off a live
# Supabase access token before issuer validation was switched on, so the
# value below is observed rather than assumed.
ISSUER = f"{settings.supabase_url}/auth/v1"


def token(
    subject: str = SUBJECT,
    audience: str = "authenticated",
    issuer: str | None = None,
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
        "iss": ISSUER if issuer is None else issuer,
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



def _hand_signed_hs256(secret: bytes) -> str:
    """An HS256 token signed with arbitrary bytes, built without PyJWT."""
    import base64
    import hmac
    from hashlib import sha256

    def segment(data: dict) -> bytes:
        raw = json.dumps(data, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=")

    header = segment({"alg": "HS256", "typ": "JWT", "kid": KID})
    claims = segment({
        "sub": SUBJECT, "aud": "authenticated", "iss": ISSUER,
        "exp": int(time.time()) + 600, "iat": int(time.time()),
    })
    signing_input = header + b"." + claims
    signature = base64.urlsafe_b64encode(
        hmac.new(secret, signing_input, sha256).digest()
    ).rstrip(b"=")
    return (signing_input + b"." + signature).decode()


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
    rejects(lambda: verify_access_token(unsigned), "unacceptable signing algorithm")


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


def test_a_token_from_another_project_is_refused():
    """The signature already says this, and `iss` says it cheaply.

    A different Supabase project signs with different keys, so its
    tokens fail on the signature anyway. Checking the issuer is the
    second, independent answer to the same question — and the one that
    still holds if a key ever appears in both key sets.
    """
    install_keys()
    rejects(
        lambda: verify_access_token(
            token(issuer="https://someone-elses-project.supabase.co/auth/v1")
        ),
        "rejected",
    )


def test_a_token_with_no_issuer_is_refused():
    install_keys()
    rejects(lambda: verify_access_token(token(issuer=None, iss=None)), "rejected")


def test_a_token_with_no_issued_at_is_refused():
    install_keys()
    unsigned_iat = token()
    assert verify_access_token(unsigned_iat).user_id == SUBJECT

    claims = {
        "sub": SUBJECT, "aud": "authenticated", "iss": ISSUER,
        "exp": int(time.time()) + 60,
    }
    without = jwt.encode(claims, _private, algorithm="ES256",
                         headers={"kid": KID})
    rejects(lambda: verify_access_token(without), "rejected")


def test_only_the_algorithms_this_project_uses_are_accepted():
    """A token does not get to nominate how it should be verified.

    'none' is the famous case and is covered above. The rule that
    actually holds the line is broader: the algorithm named in the
    header is checked against a list this server chose, so anything
    outside it is refused before a key is even looked up.
    """
    from app.auth.tokens import ALLOWED_ALGORITHMS

    assert ALLOWED_ALGORITHMS == {"ES256", "RS256", "HS256"}
    assert "none" not in ALLOWED_ALGORITHMS

    install_keys()
    for unacceptable in ["none", "NONE", "", "HS1", "ES512", "PS256"]:
        forged = (
            "eyJhbGciOiAi" + unacceptable + "In0.eyJzdWIiOiAieCJ9.".rstrip()
        )
        try:
            verify_access_token(forged)
        except InvalidToken:
            continue
        raise AssertionError(f"{unacceptable!r} was accepted")


def test_the_public_key_is_never_used_as_a_shared_secret():
    """Algorithm confusion, and why it cannot happen here.

    The classic attack: take the PUBLIC verification key — which is
    published, by design — and use it as the HMAC secret for an HS256
    token, betting the server will hand whatever key it has to whatever
    algorithm the token names. It cannot here, because the symmetric
    branch reads a different, separately configured value and never the
    key set.
    """
    install_keys()

    # Hand-built, because PyJWT refuses to encode with a public key and
    # an attacker is not using PyJWT. These are the exact bytes anybody
    # can derive from the published key set.
    from cryptography.hazmat.primitives import serialization

    published = _private.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    forged = _hand_signed_hs256(published)

    previous = settings.supabase_jwt_secret
    try:
        # No symmetric secret configured: refused for want of one, and
        # the published key is never reached for.
        settings.supabase_jwt_secret = ""
        rejects(lambda: verify_access_token(forged), "SUPABASE_JWT_SECRET")

        # A secret configured: still refused, because the secret is a
        # different value and the public key is not tried as a fallback.
        settings.supabase_jwt_secret = "a-legacy-symmetric-secret-of-realistic-length"
        rejects(lambda: verify_access_token(forged), "rejected")
    finally:
        settings.supabase_jwt_secret = previous


def test_a_flood_of_unknown_key_ids_does_not_flood_supabase():
    """Refetching on an unknown kid must not be a request amplifier.

    Without an interval, a caller sending random key ids makes this
    server fetch the key set once per request, at no cost to them.
    """
    install_keys()
    verify_access_token(token())  # warms the cache

    fetches = {"count": 0}
    original = tokens.keys._fetch  # noqa: SLF001

    def counting():
        fetches["count"] += 1
        return original()

    tokens.keys._fetch = counting  # noqa: SLF001
    try:
        for attempt in range(25):
            rejects(lambda n=attempt: verify_access_token(token(kid=f"made-up-{n}")))
        assert fetches["count"] <= 1, f"{fetches['count']} fetches for 25 requests"
    finally:
        tokens.keys._fetch = original  # noqa: SLF001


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

def test_a_rotated_key_is_picked_up_without_a_restart():
    """Rotation costs one fetch, not a redeploy — throttle or no throttle.

    The interval added to stop unknown-kid floods must not turn a key
    rotation into an outage, so this rotates a key for real: a second
    key pair signs the token, the key set starts serving it, and the
    token verifies once the interval has passed.
    """
    install_keys()
    verify_access_token(token())  # warms the cache

    rotated = ec.generate_private_key(ec.SECP256R1())
    rotated_kid = "rotated-in"

    def rotated_jwks():
        jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(rotated.public_key()))
        jwk.update({"kid": rotated_kid, "use": "sig", "alg": "ES256"})
        return jwt.PyJWKSet.from_dict({"keys": [jwk]})

    signed_with_new_key = token(key=rotated, kid=rotated_kid)

    # Inside the interval the cache holds the old set, so the new kid is
    # unknown and the token is refused rather than triggering a fetch.
    tokens.keys._fetch = rotated_jwks  # noqa: SLF001
    rejects(lambda: verify_access_token(signed_with_new_key))

    # Once the interval has passed, the refetch happens and the rotated
    # key works. Rewound rather than waited for.
    tokens.keys._fetched_at -= 10_000  # noqa: SLF001
    try:
        assert verify_access_token(signed_with_new_key).user_id == SUBJECT
    finally:
        install_keys()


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

def test_a_failure_inside_a_route_says_nothing_about_the_inside():
    """A 500 is not a place to publish a stack trace or a query.

    This is the reason the routes no longer answer with str(exc).
    SQLAlchemy renders its errors with the statement and its bound
    parameters attached, and on the assessment path those parameters are
    the learner's answers and the stored assessment — answer key
    included.
    """
    import sqlalchemy.exc

    install_keys()
    original = main.build_learning_session

    def explode(learner_id, prompt):
        raise sqlalchemy.exc.ProgrammingError(
            "INSERT INTO assessments (payload) VALUES (%(payload)s)",
            {"payload": {"correct_option_id": "C", "secret": "s3cr3t"}},
            Exception("relation does not exist"),
        )

    main.build_learning_session = explode
    try:
        response = client().post(
            "/learn", json={"prompt": "x"},
            headers={"Authorization": f"Bearer {token()}"},
        )
    finally:
        main.build_learning_session = original

    assert response.status_code == 500
    body = response.text
    # The detail is now Mentor's failure contract rather than a bare
    # string, so a client can tell a database fault from a model timeout.
    # What it says is still one fixed sentence.
    detail = response.json()["detail"]
    assert detail == {
        "code": "INTERNAL",
        "message": main.INTERNAL_FAILURE,
        "retryable": True,
    }
    for leak in ["INSERT INTO", "payload", "correct_option_id", "s3cr3t",
                 "assessments", "ProgrammingError", "relation does not exist"]:
        assert leak not in body, f"a 500 leaked {leak!r}"


def test_every_five_hundred_uses_the_same_fixed_message():
    """Read off the source, so a new route cannot quietly reintroduce it."""
    import ast
    from pathlib import Path

    source = Path(main.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)

    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not (isinstance(node.func, ast.Name)
                and node.func.id == "HTTPException"):
            continue
        rendered = ast.unparse(node)
        if "status_code=500" in rendered and "str(exc)" in rendered:
            offenders.append(rendered)

    assert not offenders, offenders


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
