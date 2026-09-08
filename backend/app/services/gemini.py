from google import genai

from app.config import settings

_client: genai.Client | None = None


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
