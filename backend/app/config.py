import os

from dotenv import load_dotenv

load_dotenv()


class Settings:
    """Central place to read environment-driven config.

    Add new settings here as the project grows instead of calling
    os.environ.get(...) throughout the codebase.
    """

    gemini_api_key: str = os.environ.get("GEMINI_API_KEY", "")
    gemini_model: str = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

    def validate(self) -> None:
        if not self.gemini_api_key:
            raise RuntimeError(
                "GEMINI_API_KEY is not set. Add it to backend/.env"
            )


settings = Settings()
