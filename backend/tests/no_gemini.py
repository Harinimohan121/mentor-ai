"""A hard stop between the test suite and the real Gemini API.

Phase 1 established the need for this the expensive way: an orchestrator
call was rewired to a function the stubs no longer replaced, and the
suite quietly spent live quota until it was killed. An invalid API key
is not a fix — it turns a silent network call into a slow authentication
failure, and the call is still made.

This is structural instead. Every path to the API goes through
app.services.gemini.get_client(), which builds the client before any
request is sent, so replacing that one function closes every route at
once: generate_reply, generate_structured, and any agent holding its own
imported reference to either, because those references still call
get_client() inside.

Production behaviour is untouched. Nothing in app/ imports this module;
it is installed by the test entry points only.
"""

from app.services import gemini


class RealGeminiCallForbidden(AssertionError):
    """A test tried to reach the live Gemini API."""


_real_get_client = gemini.get_client
_installed = False


def _forbidden(*args, **kwargs):
    raise RealGeminiCallForbidden(
        "Real Gemini calls are forbidden during tests.\n"
        "Something reached app.services.gemini.get_client(), which means a "
        "code path is not stubbed — most likely an agent function was "
        "renamed or rewired and a stub still patches the old name.\n"
        "Fix the stub rather than relaxing this guard."
    )


def install() -> None:
    """Close the route to the API. Safe to call more than once."""
    global _installed
    gemini.get_client = _forbidden
    _installed = True


def uninstall() -> None:
    """Restore real access. For a deliberate live check, never for tests."""
    global _installed
    gemini.get_client = _real_get_client
    _installed = False


def is_installed() -> bool:
    return _installed
