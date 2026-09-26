"""Proving who sent a request, without asking Supabase every time.

Mentor does not issue tokens, check passwords or manage sessions —
Supabase Auth does all of that, and reimplementing any of it would mean
writing the one part of an application that is easiest to get quietly
wrong. What is left for this project is the other half: given a token
somebody presents, decide whether to believe it.

That is done locally. Supabase signs access tokens with a key whose
public half it publishes at a JWKS endpoint, so the signature can be
checked here with no network call per request and no credential that
could act as a user. In particular the service-role key is not used and
is not configured: nothing in Mentor needs the ability to impersonate
anyone.

Two signing arrangements exist in the wild and both are supported,
because which one a project uses is the project's choice and not this
code's business:

  asymmetric (ES256 / RS256)  the current default. Public keys come
                              from JWKS and are cached; an unknown key
                              id refetches once, which is what makes
                              key rotation a non-event.
  symmetric  (HS256)          the legacy arrangement, verified with
                              SUPABASE_JWT_SECRET if one is configured.

What is verified, and why each matters: the signature (the token was
issued by this project), `exp` (it has not expired), `aud` (it is an
access token for an authenticated user, not some other audience), and
that `sub` is present and is a UUID (it names a user). A token missing
any of those is refused rather than half-trusted.
"""

from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass

import jwt
from jwt import PyJWKSet

from app.config import settings

logger = logging.getLogger(__name__)

# How long to wait for the key set. Fetched rarely — once, and again
# only when a token arrives signed by a key id that is not cached — so
# this is a startup-shaped cost, not a per-request one.
_JWKS_TIMEOUT_SECONDS = 10


class InvalidToken(Exception):
    """The presented token cannot be trusted. The reason is never returned.

    Callers turn this into a plain 401. The message is for the server
    log: telling a caller whether their token was expired, malformed or
    signed by the wrong key helps an attacker more than a user.
    """


@dataclass(frozen=True)
class AuthenticatedUser:
    """Who the token says is asking.

    `user_id` is the Supabase Auth UUID, and it is the learner identity
    everywhere downstream. Nothing else is trusted for that purpose —
    especially not a value from a request body.

    `email` is carried for display only. It is never a key, never
    compared, and never used to find a row.
    """

    user_id: str
    email: str | None = None
    role: str | None = None

    @property
    def learner_id(self) -> str:
        """The learner model's identity for this person.

        Deliberately the same value as the auth id rather than a
        mapping. A second identifier would be a second thing that can
        disagree, and there is nothing for it to buy.
        """
        return self.user_id


class _KeyCache:
    """The project's public signing keys, fetched once and kept.

    Refetches only when asked for a key id it does not have, so a
    rotation costs one extra fetch and nothing else. Guarded by a lock
    because uvicorn serves requests on threads and two of them arriving
    together should cost one fetch, not two.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._keys: PyJWKSet | None = None

    def clear(self) -> None:
        with self._lock:
            self._keys = None

    def key_for(self, kid: str | None):
        with self._lock:
            if self._keys is not None:
                found = self._find(kid)
                if found is not None:
                    return found
            self._keys = self._fetch()
            found = self._find(kid)

        if found is None:
            raise InvalidToken(f"no published signing key matches kid {kid!r}")
        return found

    def _find(self, kid: str | None):
        if self._keys is None:
            return None
        for key in self._keys.keys:
            if kid is None or key.key_id == kid:
                return key
        return None

    def _fetch(self) -> PyJWKSet:
        if not settings.supabase_url:
            raise InvalidToken("SUPABASE_URL is not configured")
        try:
            request = urllib.request.Request(
                settings.jwks_url,
                headers={"apikey": settings.supabase_anon_key},
            )
            with urllib.request.urlopen(
                request, timeout=_JWKS_TIMEOUT_SECONDS
            ) as response:
                document = json.load(response)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise InvalidToken(f"could not fetch signing keys: {exc}") from exc

        try:
            return PyJWKSet.from_dict(document)
        except Exception as exc:  # noqa: BLE001 - a malformed key set
            raise InvalidToken(f"signing key set is unusable: {exc}") from exc


keys = _KeyCache()


def _claims(token: str) -> dict:
    """Verify the signature and the registered claims, then return them."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise InvalidToken(f"unreadable token header: {exc}") from exc

    algorithm = header.get("alg")
    if not algorithm or algorithm == "none":
        raise InvalidToken("token names no signing algorithm")

    options = {"require": ["exp", "sub"], "verify_aud": True}

    if algorithm.startswith("HS"):
        # A project still signing symmetrically. Without the secret the
        # token cannot be checked, and an unverifiable token is refused
        # rather than decoded and believed.
        if not settings.supabase_jwt_secret:
            raise InvalidToken(
                "token is symmetrically signed but SUPABASE_JWT_SECRET is not set"
            )
        secret = settings.supabase_jwt_secret
    else:
        secret = keys.key_for(header.get("kid")).key

    try:
        return jwt.decode(
            token,
            secret,
            algorithms=[algorithm],
            audience=settings.supabase_jwt_audience,
            options=options,
        )
    except jwt.PyJWTError as exc:
        raise InvalidToken(f"token rejected: {exc}") from exc


def verify_access_token(token: str) -> AuthenticatedUser:
    """Who this token belongs to, or InvalidToken.

    The `sub` claim is parsed as a UUID rather than taken as a string.
    Every row Mentor stores is keyed by that value, so something which
    merely looks like an id must not reach persistence and become a
    learner nobody can ever authenticate as again.
    """
    if not token or not token.strip():
        raise InvalidToken("no token presented")

    claims = _claims(token.strip())

    subject = claims.get("sub")
    try:
        user_id = str(uuid.UUID(str(subject)))
    except (ValueError, AttributeError, TypeError) as exc:
        raise InvalidToken("token subject is not a user id") from exc

    return AuthenticatedUser(
        user_id=user_id,
        email=claims.get("email"),
        role=claims.get("role"),
    )


def bearer_token(authorization: str | None) -> str:
    """Pull the credential out of an Authorization header.

    Strict about the scheme. 'Bearer' is what Supabase issues and what
    the frontend sends; accepting anything else would mean accepting a
    credential this code has no way to verify.
    """
    if not authorization:
        raise InvalidToken("no Authorization header")

    scheme, _, credential = authorization.partition(" ")
    if scheme.lower() != "bearer":
        raise InvalidToken("Authorization header is not a Bearer credential")
    if not credential.strip():
        raise InvalidToken("Bearer credential is empty")
    return credential.strip()
