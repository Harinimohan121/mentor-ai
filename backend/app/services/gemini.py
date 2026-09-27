from typing import TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel

from app.config import settings
from app.services.llm_errors import LLMFailure, classify

_client: genai.Client | None = None

T = TypeVar("T", bound=BaseModel)

# Gemini intermittently returns 503 ("model overloaded") and 429 (rate
# limited). A single /learn request already fans out to several sequential
# model calls, so without retries one transient blip fails the whole
# pipeline. Configured on the client so every call made through this module
# is covered and no agent needs to know retries exist.
#
# Only genuinely transient statuses are listed: 4xx validation errors and
# malformed-response errors are NOT retried, since retrying them would just
# fail again more slowly.
#
# 504 is deliberately absent too, and that was re-examined rather than
# assumed. A 504 DEADLINE_EXCEEDED arrives after the provider has already
# spent its full ~60s deadline, so one automatic retry doubles the wait
# for a single agent step to two minutes — inside a /learn request that
# makes five such calls in sequence, with the learner watching a spinner.
# A 503 comes back almost at once; a 504 does not. The better answer to a
# 504 is to fail the request clearly and let the learner retry it, which
# the frontend now offers. This stays the ONE retry boundary: nothing
# above it — no agent, no orchestrator, no route — retries anything.
RETRY_OPTIONS = types.HttpRetryOptions(
    attempts=4,  # the original request plus up to 3 retries
    initial_delay=1.0,  # seconds before the first retry
    exp_base=2.0,  # then ~2s, ~4s
    max_delay=8.0,
    http_status_codes=[429, 503],
)

# Without an explicit timeout a stalled connection hangs the request
# forever — observed in practice, with the server holding a /learn/respond
# open for 400s until the client gave up. A normal call takes 5-15s, so 60s
# is generous for a slow one while still failing fast on a stall.
REQUEST_TIMEOUT_MS = 60_000


def get_client() -> genai.Client:
    """Lazily create a single shared Gemini client."""
    global _client
    if _client is None:
        settings.validate()
        _client = genai.Client(
            api_key=settings.gemini_api_key,
            http_options=types.HttpOptions(
                retry_options=RETRY_OPTIONS,
                timeout=REQUEST_TIMEOUT_MS,
            ),
        )
    return _client


def _call(request):
    """Run one Gemini request, and name what went wrong if it did.

    Adds no retry — the client above already retried what is worth
    retrying. What it adds is classification: a provider exception comes
    out as an LLMFailure with a kind the rest of Mentor can act on, and
    anything it cannot classify comes out unchanged, because an error it
    does not recognise is a bug and must not be disguised as the model
    being busy.

    A missing key is named as a configuration failure rather than left as
    the RuntimeError get_client raises for it. get_client still runs
    first, so the test suite's guard — which replaces it — is reached
    before any key check, with or without a key in the environment.
    """
    try:
        client = get_client()
    except RuntimeError as exc:
        if not settings.gemini_api_key:
            raise LLMFailure("configuration", "GEMINI_API_KEY is not set") from exc
        raise
    try:
        return request(client)
    except LLMFailure:
        raise
    except Exception as exc:
        failure = classify(exc)
        if failure is None:
            raise
        raise failure from exc


def generate_reply(prompt: str) -> str:
    """Send a single prompt to Gemini and return the text response."""
    response = _call(
        lambda client: client.models.generate_content(
            model=settings.gemini_model,
            contents=prompt,
        )
    )
    return response.text or ""


def generate_structured(
    prompt: str,
    schema: type[T],
    system_instruction: str | None = None,
) -> T:
    """Send a prompt to Gemini and parse the response into `schema`.

    Used by agents that need structured JSON output (e.g. Concept Analysis)
    instead of free-form text, so downstream agents can consume the result
    directly instead of re-parsing prose.
    """
    response = _call(
        lambda client: client.models.generate_content(
            model=settings.gemini_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json",
                response_schema=schema,
            ),
        )
    )
    parsed = response.parsed
    if parsed is None:
        # The call succeeded and returned nothing usable. Named as bad
        # output rather than a generic ValueError, and nothing is
        # manufactured in its place: a lesson Mentor invented because the
        # model's JSON was empty would be worse than no lesson.
        raise LLMFailure(
            "invalid_output",
            f"Gemini did not return output matching {schema.__name__}",
        )
    return parsed
