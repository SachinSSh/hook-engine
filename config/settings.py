# config/settings.py
# ─────────────────────────────────────────────────────────────────────────────
# Central configuration for the entire Hook Mining Engine.
# All settings are read from environment variables (or .env file).
# No module in this project calls os.getenv() directly — everything flows here.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

from enum import Enum
from functools import lru_cache
from typing import Annotated

from pydantic import (
    AnyUrl,
    Field,
    PostgresDsn,
    RedisDsn,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict


# ── Enums ────────────────────────────────────────────────────────────────────

class Environment(str, Enum):
    DEVELOPMENT = "development"
    STAGING     = "staging"
    PRODUCTION  = "production"


class LogLevel(str, Enum):
    DEBUG    = "DEBUG"
    INFO     = "INFO"
    WARNING  = "WARNING"
    ERROR    = "ERROR"
    CRITICAL = "CRITICAL"


class Platform(str, Enum):
    REDDIT      = "reddit"
    HACKERNEWS  = "hackernews"
    LINKEDIN    = "linkedin"
    TWITTER     = "twitter"


class LLMProvider(str, Enum):
    """Supported LLM providers for hook classification."""
    OPENAI  = "openai"
    GROQ    = "groq"
    GEMINI  = "gemini"


# ── Settings ──────────────────────────────────────────────────────────────────

class Settings(BaseSettings):
    """
    Single source of truth for all runtime configuration.

    Reads from .env or environment variables.
    All fields are fully typed and validated at startup.
    If a required variable is missing → startup fails immediately with a clear error.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",           # Silently ignore any unknown env vars
    )

    # ── App ──────────────────────────────────────────────────────────────────
    APP_NAME: str                   = "hook-mining-engine"
    APP_VERSION: str                = "1.0.0"
    ENVIRONMENT: Environment        = Environment.DEVELOPMENT
    LOG_LEVEL: LogLevel             = LogLevel.INFO
    DEBUG: bool                     = False

    # ── Database (PostgreSQL + pgvector) ──────────────────────────────────────
    DATABASE_URL: PostgresDsn
    DATABASE_POOL_SIZE: int         = Field(default=10,  ge=2,   le=50)
    DATABASE_MAX_OVERFLOW: int      = Field(default=20,  ge=0,   le=100)
    DATABASE_POOL_TIMEOUT: int      = Field(default=30,  ge=5,   le=120)
    DATABASE_ECHO_SQL: bool         = False  # Set True only for local debug

    # ── Redis ────────────────────────────────────────────────────────────────
    REDIS_URL: RedisDsn
    REDIS_POOL_SIZE: int            = Field(default=10,  ge=2,   le=50)
    REDIS_SOCKET_TIMEOUT: float     = Field(default=5.0, ge=1.0, le=30.0)

    # ── Celery ───────────────────────────────────────────────────────────────
    CELERY_BROKER_URL: str          = ""       # Defaults to REDIS_URL at runtime
    CELERY_RESULT_BACKEND: str      = ""       # Defaults to REDIS_URL at runtime
    CELERY_TASK_SOFT_TIME_LIMIT: int = 3600    # 1 hour
    CELERY_TASK_TIME_LIMIT: int      = 7200    # 2 hours hard limit

    # ── Reddit API (PRAW) ─────────────────────────────────────────────────────
    REDDIT_CLIENT_ID: str
    REDDIT_CLIENT_SECRET: str
    REDDIT_USER_AGENT: str          = "HookMiningEngine/1.0"
    REDDIT_SUBREDDITS: list[str]    = [
        "entrepreneur", "marketing", "copywriting",
        "startups", "socialmedia", "content_marketing",
        "smallbusiness", "growthhacking",
    ]
    REDDIT_MIN_UPVOTES: int         = Field(default=100,  ge=10)
    REDDIT_POST_LIMIT: int          = Field(default=250,  ge=10,  le=1000)

    # ── HackerNews API ────────────────────────────────────────────────────────
    HACKERNEWS_MIN_POINTS: int      = Field(default=200,  ge=10)
    HACKERNEWS_POST_LIMIT: int      = Field(default=250,  ge=10,  le=500)

    # ── Twitter / X API v2 ────────────────────────────────────────────────────
    TWITTER_BEARER_TOKEN: str       = ""
    TWITTER_MIN_LIKES: int          = Field(default=500,  ge=50)
    TWITTER_MIN_RETWEETS: int       = Field(default=100,  ge=10)
    TWITTER_POST_LIMIT: int         = Field(default=250,  ge=10,  le=500)

    # ── LinkedIn Data API (RapidAPI) ──────────────────────────────────────────
    LINKEDIN_RAPIDAPI_KEY: str      = ""
    LINKEDIN_RAPIDAPI_HOST: str     = "linkedin-data-api.p.rapidapi.com"
    LINKEDIN_MIN_REACTIONS: int     = Field(default=200,  ge=50)
    LINKEDIN_POST_LIMIT: int        = Field(default=250,  ge=10,  le=500)

    # ── LLM Provider ──────────────────────────────────────────────────────────
    # Which LLM provider to use: "openai", "groq", or "gemini"
    LLM_PROVIDER: LLMProvider       = LLMProvider.GROQ  # Default to free tier

    # ── OpenAI (optional — only needed if LLM_PROVIDER=openai) ───────────────
    OPENAI_API_KEY: str             = ""       # Optional: set if using OpenAI
    OPENAI_MODEL: str               = "gpt-4o-mini"
    OPENAI_BASE_URL: str            = ""       # Leave empty for default OpenAI endpoint

    # ── Groq (free tier — recommended for development) ───────────────────────
    # Get a free key at: https://console.groq.com/keys
    GROQ_API_KEY: str               = ""       # Optional: set if using Groq
    GROQ_MODEL: str                 = "llama-3.3-70b-versatile"
    GROQ_BASE_URL: str              = "https://api.groq.com/openai/v1"

    # ── Google Gemini (free tier via AI Studio) ──────────────────────────────
    # Get a free key at: https://aistudio.google.com/apikey
    GEMINI_API_KEY: str             = ""       # Optional: set if using Gemini
    GEMINI_MODEL: str               = "gemini-2.0-flash"
    GEMINI_BASE_URL: str            = "https://generativelanguage.googleapis.com/v1beta/openai/"

    # ── Shared LLM settings ──────────────────────────────────────────────────
    LLM_MAX_TOKENS: int             = Field(default=500,  ge=100, le=4096)
    LLM_TEMPERATURE: float          = Field(default=0.1,  ge=0.0, le=1.0)
    LLM_BATCH_SIZE: int             = Field(default=20,   ge=1,   le=50)
    LLM_MAX_RETRIES: int            = Field(default=3,    ge=1,   le=10)
    LLM_TIMEOUT: float              = Field(default=60.0, ge=10.0)

    # ── Backwards compatibility aliases (used by existing code) ──────────────
    @property
    def OPENAI_MAX_TOKENS(self) -> int:
        return self.LLM_MAX_TOKENS

    @property
    def OPENAI_TEMPERATURE(self) -> float:
        return self.LLM_TEMPERATURE

    @property
    def OPENAI_BATCH_SIZE(self) -> int:
        return self.LLM_BATCH_SIZE

    @property
    def OPENAI_MAX_RETRIES(self) -> int:
        return self.LLM_MAX_RETRIES

    @property
    def OPENAI_TIMEOUT(self) -> float:
        return self.LLM_TIMEOUT

    # ── Embeddings ────────────────────────────────────────────────────────────
    EMBEDDING_MODEL: str            = "all-MiniLM-L6-v2"
    EMBEDDING_DIMENSION: int        = Field(default=384, ge=128, le=1536)
    EMBEDDING_BATCH_SIZE: int       = Field(default=64,  ge=8,   le=256)

    # ── Pipeline / Crawler ────────────────────────────────────────────────────
    PLATFORMS_ENABLED: list[str]    = ["reddit", "hackernews", "linkedin", "twitter"]
    WEEKLY_TARGET_POST_COUNT: int   = Field(default=1000, ge=100, le=10000)
    VIRALITY_THRESHOLD_SCORE: float = Field(default=60.0, ge=0.0, le=100.0)
    CRAWL_CONCURRENCY: int          = Field(default=32,   ge=4,   le=128)
    CRAWL_DOWNLOAD_DELAY: float     = Field(default=0.5,  ge=0.0, le=10.0)
    CRAWL_MAX_RETRIES: int          = Field(default=3,    ge=1,   le=10)
    CRAWL_REQUEST_TIMEOUT: float    = Field(default=30.0, ge=5.0, le=120.0)

    # ── Hook Extraction ───────────────────────────────────────────────────────
    HOOK_MIN_CHARS: int             = Field(default=10,  ge=5,   le=50)
    HOOK_MAX_CHARS: int             = Field(default=280, ge=50,  le=1000)
    HOOK_MAX_SENTENCES: int         = Field(default=3,   ge=1,   le=5)

    # ── Trend Detection ───────────────────────────────────────────────────────
    TREND_RISING_THRESHOLD: float   = Field(default=0.30, ge=0.05, le=1.0)
    TREND_LOOKBACK_WEEKS: int       = Field(default=4,    ge=1,    le=12)

    # ── Observability ─────────────────────────────────────────────────────────
    PROMETHEUS_PORT: int            = Field(default=9100, ge=1024, le=65535)
    SENTRY_DSN: str                 = ""        # Optional: error tracking

    # ── HTTP Client ───────────────────────────────────────────────────────────
    HTTP_MAX_CONNECTIONS: int       = Field(default=100, ge=10, le=500)
    HTTP_MAX_KEEPALIVE: int         = Field(default=20,  ge=5,  le=100)

    # ─────────────────────────────────────────────────────────────────────────
    # Validators
    # ─────────────────────────────────────────────────────────────────────────

    @field_validator("PLATFORMS_ENABLED")
    @classmethod
    def validate_platforms(cls, v: list[str]) -> list[str]:
        valid = {p.value for p in Platform}
        for platform in v:
            if platform not in valid:
                raise ValueError(
                    f"Invalid platform '{platform}'. "
                    f"Must be one of: {sorted(valid)}"
                )
        if not v:
            raise ValueError("At least one platform must be enabled.")
        return v

    @model_validator(mode="after")
    def validate_llm_provider_has_key(self) -> "Settings":
        """
        Validate that the selected LLM_PROVIDER has a corresponding API key set.
        At least one provider must be configured.
        """
        provider = self.LLM_PROVIDER
        if provider == LLMProvider.OPENAI and not self.OPENAI_API_KEY:
            raise ValueError(
                "LLM_PROVIDER is 'openai' but OPENAI_API_KEY is not set. "
                "Set OPENAI_API_KEY, or switch to LLM_PROVIDER=groq or LLM_PROVIDER=gemini."
            )
        if provider == LLMProvider.GROQ and not self.GROQ_API_KEY:
            raise ValueError(
                "LLM_PROVIDER is 'groq' but GROQ_API_KEY is not set. "
                "Get a free key at: https://console.groq.com/keys"
            )
        if provider == LLMProvider.GEMINI and not self.GEMINI_API_KEY:
            raise ValueError(
                "LLM_PROVIDER is 'gemini' but GEMINI_API_KEY is not set. "
                "Get a free key at: https://aistudio.google.com/apikey"
            )
        return self

    @model_validator(mode="after")
    def set_celery_defaults(self) -> "Settings":
        """If CELERY_BROKER_URL not explicitly set, use REDIS_URL."""
        redis_url = str(self.REDIS_URL)
        if not self.CELERY_BROKER_URL:
            self.CELERY_BROKER_URL = redis_url
        if not self.CELERY_RESULT_BACKEND:
            self.CELERY_RESULT_BACKEND = redis_url
        return self

    @model_validator(mode="after")
    def validate_hook_chars(self) -> "Settings":
        if self.HOOK_MIN_CHARS >= self.HOOK_MAX_CHARS:
            raise ValueError("HOOK_MIN_CHARS must be less than HOOK_MAX_CHARS")
        return self

    # ─────────────────────────────────────────────────────────────────────────
    # Computed helpers
    # ─────────────────────────────────────────────────────────────────────────

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == Environment.PRODUCTION

    @property
    def is_development(self) -> bool:
        return self.ENVIRONMENT == Environment.DEVELOPMENT

    @property
    def database_url_sync(self) -> str:
        """Return psycopg2-compatible (sync) DATABASE_URL for Alembic migrations."""
        return str(self.DATABASE_URL).replace(
            "postgresql+asyncpg://",
            "postgresql+psycopg2://"
        )

    @property
    def enabled_platforms(self) -> list[Platform]:
        return [Platform(p) for p in self.PLATFORMS_ENABLED]

    @property
    def active_llm_api_key(self) -> str:
        """Return the API key for the currently selected LLM provider."""
        mapping = {
            LLMProvider.OPENAI: self.OPENAI_API_KEY,
            LLMProvider.GROQ:   self.GROQ_API_KEY,
            LLMProvider.GEMINI: self.GEMINI_API_KEY,
        }
        return mapping[self.LLM_PROVIDER]

    @property
    def active_llm_model(self) -> str:
        """Return the model name for the currently selected LLM provider."""
        mapping = {
            LLMProvider.OPENAI: self.OPENAI_MODEL,
            LLMProvider.GROQ:   self.GROQ_MODEL,
            LLMProvider.GEMINI: self.GEMINI_MODEL,
        }
        return mapping[self.LLM_PROVIDER]

    @property
    def active_llm_base_url(self) -> str | None:
        """Return the base URL for the currently selected LLM provider."""
        mapping = {
            LLMProvider.OPENAI: self.OPENAI_BASE_URL or None,
            LLMProvider.GROQ:   self.GROQ_BASE_URL,
            LLMProvider.GEMINI: self.GEMINI_BASE_URL,
        }
        return mapping[self.LLM_PROVIDER]


# ── Singleton accessor ────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """
    Returns a cached Settings instance.
    Called once at startup; all modules import this function.

    Usage:
        from config.settings import get_settings
        settings = get_settings()
    """
    return Settings()