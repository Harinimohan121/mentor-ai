import os

from dotenv import load_dotenv

load_dotenv()


class Settings:
    """Central place to read environment-driven config.

    Add new settings here as the project grows instead of calling
    os.environ.get(...) throughout the codebase.
    """

    gemini_api_key: str = os.environ.get("GEMINI_API_KEY", "")
    # 2.5-era models now 404 for new API keys, so the fallback tracks a
    # currently-available lite model. GEMINI_MODEL in .env overrides this.
    gemini_model: str = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

    # Browsers block cross-origin calls unless the API says otherwise, and
    # the frontend dev server runs on a different port to this API. Vite's
    # default is 5173; both loopback spellings are listed because a browser
    # treats them as separate origins. Override in .env for any other host;
    # nothing here is a deployment URL.
    cors_origins: list[str] = [
        origin.strip()
        for origin in os.environ.get(
            "CORS_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173",
        ).split(",")
        if origin.strip()
    ]

    # Which voice narrates a lesson video.
    #   silent  correctly timed silence — the default, and what tests use
    #   system  the operating system's own voice, via pyttsx3 if installed
    # A hosted provider would be a third value and an adapter in
    # services/tts.py; no key belongs here, only the choice.
    tts_provider: str = os.environ.get("TTS_PROVIDER", "silent")

    def validate(self) -> None:
        if not self.gemini_api_key:
            raise RuntimeError(
                "GEMINI_API_KEY is not set. Add it to backend/.env"
            )


settings = Settings()
