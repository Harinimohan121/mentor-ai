"""A hard stop between the unit suite and the developer's real database.

The same idea as no_gemini.py, for the same reason. A `.env` on a
developer's machine has a live Supabase URL in it, and the moment
persistence became configurable by environment variable, running
`python tests/test_video_jobs.py` started writing to a real project —
quietly, and with the developer's own learners in it.

Structural rather than careful. Everything that asks whether there is a
database goes through `settings.database_url`: `is_configured()` reads
it on every call, `session_scope()` becomes a no-op without it, and both
stores stay in memory. Emptying that one value closes every route at
once, including the ones a future change adds.

The unit suite is therefore about rules, not storage — mastery,
marking, the misconception lifecycle, job transitions — and none of it
needs a connection string to run or to be believed.

Whether those rules survive a real PostgreSQL round-trip is a different
question, asked by test_persistence.py, which opts in explicitly.
"""

from app.config import settings

_real_url = settings.database_url
_installed = False


def install() -> None:
    """Make the process believe no database is configured."""
    global _installed
    settings.database_url = ""
    _installed = True


def uninstall() -> None:
    """Restore the configured database. For the integration tests only."""
    global _installed
    settings.database_url = _real_url
    _installed = False


def is_installed() -> bool:
    return _installed


def configured_url() -> str:
    """The real DATABASE_URL, for a test that deliberately wants one."""
    return _real_url
