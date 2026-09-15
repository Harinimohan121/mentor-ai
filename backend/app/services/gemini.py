from typing import TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel

from app.config import settings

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


def generate_reply(prompt: str) -> str:
    """Send a single prompt to Gemini and return the text response."""
    client = get_client()
    response = client.models.generate_content(
        model=settings.gemini_model,
        contents=prompt,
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
    client = get_client()
    response = client.models.generate_content(
        model=settings.gemini_model,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_instruction,
            response_mime_type="application/json",
            response_schema=schema,
        ),
    )
    parsed = response.parsed
    if parsed is None:
        raise ValueError(f"Gemini did not return output matching {schema.__name__}")
    return parsed
