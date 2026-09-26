import os
import re

from dotenv import load_dotenv

load_dotenv()


def _normalize_database_url(raw: str) -> str:
    """Make a Supabase connection string say which driver to use.

    Supabase hands out `postgresql://...`, which SQLAlchemy resolves to
    whichever DBAPI it finds first — historically psycopg2. This project
    uses psycopg 3, so the driver is named explicitly rather than left to
    discovery. A URL that already names one is passed through untouched,
    so `postgresql+asyncpg://` is not silently rewritten into something
    the caller did not ask for.
    """
    if not raw:
        return ""
    if "+" in raw.split("://", 1)[0]:
        return raw
    return re.sub(r"^postgres(ql)?://", "postgresql+psycopg://", raw, count=1)


class Settings:
    """Central place to read environment-driven config.

    Add new settings here as the project grows instead of calling
    os.environ.get(...) throughout the codebase.

    Nothing here is ever sent to a browser. The frontend gets its own
    two values — the Supabase project URL and the publishable anon key —
    from its own environment, and neither the database URL nor any
    Gemini credential has a route to it.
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

    # --- persistence -----------------------------------------------------
    #
    # A secret, and the reason this whole class exists: it is read here
    # and nowhere else, never logged, and never returned by a route.
    # Empty means "no database configured", which is a valid way to run
    # the project — the learner model falls back to memory, exactly as it
    # behaved before this phase, and the tests rely on that.
    database_url: str = _normalize_database_url(
        os.environ.get("DATABASE_URL", "")
    )

    # --- authentication --------------------------------------------------
    #
    # Both of these are public values. The project URL is in every
    # frontend request and the anon key is designed to be shipped to a
    # browser; neither grants anything on its own, because Supabase
    # enforces authorization on the token, not on these.
    #
    # Deliberately absent: the service-role key. Verifying an access
    # token needs the project's public signing keys, which are published
    # at the JWKS endpoint, so nothing here requires an credential that
    # can act as any user.
    supabase_url: str = os.environ.get("SUPABASE_URL", "").rstrip("/")
    supabase_anon_key: str = os.environ.get("SUPABASE_ANON_KEY", "")

    # Only for a project still signing tokens with the legacy symmetric
    # secret. A project using asymmetric keys — the current default —
    # needs nothing here, because its public keys come from JWKS.
    supabase_jwt_secret: str = os.environ.get("SUPABASE_JWT_SECRET", "")

    # What the `aud` claim of a Supabase access token says.
    supabase_jwt_audience: str = os.environ.get(
        "SUPABASE_JWT_AUDIENCE", "authenticated"
    )

    # Who issued it. GoTrue sets `iss` to the project's auth endpoint,
    # so the default is derived rather than configured — but it stays
    # overridable for a self-hosted deployment that answers on another
    # host. Checked against a live token before being relied on.
    _jwt_issuer_override: str = os.environ.get("SUPABASE_JWT_ISSUER", "")

    @property
    def supabase_jwt_issuer(self) -> str:
        """The `iss` this project's access tokens must carry."""
        if self._jwt_issuer_override:
            return self._jwt_issuer_override
        return f"{self.supabase_url}/auth/v1" if self.supabase_url else ""

    @property
    def jwks_url(self) -> str:
        """Where this project publishes the public half of its signing keys."""
        return f"{self.supabase_url}/auth/v1/.well-known/jwks.json"

    @property
    def has_database(self) -> bool:
        return bool(self.database_url)

    @property
    def has_auth(self) -> bool:
        return bool(self.supabase_url)

    def validate(self) -> None:
        if not self.gemini_api_key:
            raise RuntimeError(
                "GEMINI_API_KEY is not set. Add it to backend/.env"
            )


settings = Settings()
