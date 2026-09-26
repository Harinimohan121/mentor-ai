"""Who is asking.

Infrastructure, not domain. Nothing in this package knows what a lesson
is, what mastery means or how an assessment is marked — it answers one
question, "whose request is this", and hands the answer to everything
that does.

Mentor issues no tokens and stores no passwords. Supabase Auth owns
signup, login, sessions and credentials; this verifies the tokens it
issues, locally, against the project's published public keys.
"""

from app.auth.dependencies import (
    AuthenticatedUser,
    current_user,
    get_current_user,
    optional_user,
)

__all__ = [
    "AuthenticatedUser",
    "current_user",
    "get_current_user",
    "optional_user",
]
