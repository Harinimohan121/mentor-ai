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

    def validate(self) -> None:
        if not self.gemini_api_key:
            raise RuntimeError(
                "GEMINI_API_KEY is not set. Add it to backend/.env"
            )


settings = Settings()
