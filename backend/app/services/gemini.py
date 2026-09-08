from typing import TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel

from app.config import settings

_client: genai.Client | None = None

T = TypeVar("T", bound=BaseModel)


def get_client() -> genai.Client:
    """Lazily create a single shared Gemini client."""
    global _client
    if _client is None:
        settings.validate()
        _client = genai.Client(api_key=settings.gemini_api_key)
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
