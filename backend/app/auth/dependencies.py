"""The dependency that turns an Authorization header into a learner.

One function, used by every protected route, so there is exactly one
place where "who is this" is decided and exactly one place to audit.

Two properties it is built to guarantee:

  A failure is a 401, never an anonymous user. There is no fallback
  identity, no default learner and no development bypass, because each
  of those is a way for an unauthenticated request to end up reading
  somebody's data.

  The identity comes from the token and nothing else. A request body may
  still carry all sorts of things; none of them is consulted here.
"""

from __future__ import annotations

import logging

from fastapi import Depends, HTTPException, Request, status

from app.auth.tokens import AuthenticatedUser, InvalidToken, bearer_token
from app.auth.tokens import verify_access_token as _verify

logger = logging.getLogger(__name__)

# One sentence for every way a credential can be unacceptable. The real
# reason is logged; the caller is told only that they are not
# authenticated, because the difference between 'expired', 'malformed'
# and 'signed by the wrong key' is useful mainly to somebody guessing.
_UNAUTHENTICATED = "Not authenticated."


def _reject(reason: str) -> HTTPException:
    # Deliberately at debug: an unauthenticated request is ordinary
    # traffic, not an incident, and logging every one at warning turns
    # the log into noise. The token itself is never logged at any level.
    logger.debug("rejected request: %s", reason)
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=_UNAUTHENTICATED,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(request: Request) -> AuthenticatedUser:
    """The authenticated user behind this request, or 401.

    Reads the header directly rather than through OAuth2PasswordBearer:
    this API has no password flow of its own to describe, and the scheme
    would advertise a token endpoint that does not exist here.
    """
    try:
        token = bearer_token(request.headers.get("Authorization"))
        return _verify(token)
    except InvalidToken as exc:
        raise _reject(str(exc)) from None


def optional_user(request: Request) -> AuthenticatedUser | None:
    """The user if there is a valid one, otherwise None.

    For routes that are public but behave differently when they know who
    is asking. Not a way to make a protected route lenient.
    """
    try:
        return get_current_user(request)
    except HTTPException:
        return None


# The annotation protected routes use, so the intent reads in the
# signature: `user: CurrentUser` rather than a bare Depends.
CurrentUser = Depends(get_current_user)


def current_user(user: AuthenticatedUser = CurrentUser) -> AuthenticatedUser:
    """Alias kept for readability at call sites that prefer a function."""
    return user
