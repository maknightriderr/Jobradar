"""Runtime configuration. Every secret comes from the environment; nothing sensitive is hard-coded."""

from functools import lru_cache
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Fixed business rules (section 3 of the spec). These are constants on purpose: they are not
# user settings, so no request, agent or external content can switch them off.
APPLICATION_MODE = "prepare_and_seek_approval"
DEFAULT_MATCH_THRESHOLD = 80
SCAN_TIMEZONE = "Asia/Kolkata"
MANDATORY_SCAN_SLOTS = {"morning": "09:00", "evening": "18:00"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["development", "staging", "production", "test"] = "development"
    database_url: str = "postgresql+psycopg://postgres@localhost:5432/careeros"
    redis_url: str = ""
    db_pool_size: int = 5
    db_max_overflow: int = 5

    # Auth. SECRET_KEY signs JWTs; ENCRYPTION_KEY (Fernet, base64 32 bytes) encrypts OAuth tokens at rest.
    secret_key: str = "dev-only-change-me"  # noqa: S105 - refused in production (validate_for_runtime)
    encryption_key: str = ""
    access_token_minutes: int = 720
    owner_email: str = ""
    owner_password: str = ""
    cors_origins: str = ""
    frontend_url: str = "http://localhost:3000"
    public_api_url: str = "http://localhost:8000"

    # AI. Providers are tried in LLM_PROVIDERS order; OpenAI is primary per the spec.
    llm_providers: str = "openai,gemini,groq"
    openai_api_key: str = ""
    openai_model: str = "gpt-5-mini"
    openai_base_url: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"
    llm_timeout_sec: float = 90
    # USD per 1M tokens, "model=in/out;model=in/out". Used only for cost tracking.
    llm_prices: str = "gpt-5-mini=0.25/2.0;gemini-2.5-flash=0.30/2.50;llama-3.3-70b-versatile=0.59/0.79"
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"

    # Job sources (all optional; a source without its key is reported as "not configured").
    jsearch_api_key: str = ""
    # Copy these from the RapidAPI playground code snippet if your subscription uses a different host/path.
    jsearch_api_host: str = "jsearch.p.rapidapi.com"
    jsearch_search_path: str = "/search-v2"
    adzuna_app_id: str = ""
    adzuna_app_key: str = ""
    jooble_api_key: str = ""
    max_job_age_days: int = 7
    max_queries_per_scan: int = 4
    max_llm_scores_per_scan: int = 40

    # Gmail OAuth (Google Cloud OAuth client, "Web application").
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""

    # Optional outbound notifications (to the owner only).
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    notify_email_to: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    worker_concurrency: int = 4
    enable_internal_scheduler: bool = True
    rate_limit_per_minute: int = 120
    login_rate_limit_per_minute: int = 10

    @field_validator("database_url")
    @classmethod
    def _psycopg_driver(cls, v: str) -> str:
        # Railway/Supabase hand out postgres:// or postgresql:// URLs; SQLAlchemy needs the driver name.
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix):]
        return v

    @property
    def cors_origin_list(self) -> list[str]:
        origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        return origins or [self.frontend_url]

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    def validate_for_runtime(self) -> list[str]:
        """Problems that must block start-up in production."""
        problems = []
        if self.is_production:
            if self.secret_key in ("", "dev-only-change-me") or len(self.secret_key) < 32:
                problems.append("SECRET_KEY must be a random string of at least 32 characters")
            if not self.encryption_key:
                problems.append("ENCRYPTION_KEY must be set (Fernet key) to store OAuth tokens")
        return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()
