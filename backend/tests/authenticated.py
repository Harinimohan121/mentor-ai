"""A TestClient that is already signed in.

Routes are protected now, so a test about video jobs would otherwise be
a test about 401s. This overrides the one dependency that decides who is
asking, which is the narrowest possible seam: nothing else about the
request changes, and the route still runs exactly the code it runs in
production.

Deliberately an override rather than a real token. Minting one would
mean either a signing key in the repository or a live call to Supabase,
and a unit test that needs the internet is not a unit test. Whether a
real token is accepted is a separate question, asked by test_auth.py
against the verification code itself.

Nothing here weakens the protection it steps around — a route with no
dependency on get_current_user is unaffected by this file, which is why
test_auth.py also asserts, from the route table, which routes are
protected at all.
"""

import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from app.auth.dependencies import get_current_user  # noqa: E402
from app.auth.tokens import AuthenticatedUser  # noqa: E402

# A fixed, valid UUID. Fixed so a test can assert on it; a real UUID
# because persistence parses the learner id and would refuse anything
# that is not one.
TEST_USER_ID = "00000000-0000-4000-8000-000000000001"
OTHER_USER_ID = "00000000-0000-4000-8000-000000000002"


def user(user_id: str = TEST_USER_ID, email: str = "learner@example.test"):
    return AuthenticatedUser(user_id=user_id, email=email, role="authenticated")


def fresh_user() -> AuthenticatedUser:
    """A user nobody else in the suite shares."""
    return AuthenticatedUser(user_id=str(uuid.uuid4()), email="fresh@example.test")


def sign_in(as_user: AuthenticatedUser | None = None) -> TestClient:
    """A client whose requests arrive already authenticated."""
    main.app.dependency_overrides[get_current_user] = lambda: as_user or user()
    return TestClient(main.app)


def sign_out() -> None:
    """Undo sign_in, so a test about rejection sees a real rejection."""
    main.app.dependency_overrides.pop(get_current_user, None)
