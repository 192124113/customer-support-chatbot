"""Central configuration. All secrets come from environment variables / .env."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    log_level: str = "INFO"
    display_timezone: str = "Asia/Kolkata"

    # LLM
    openai_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    embedding_model: str = "text-embedding-3-small"
    llm_temperature: float = 0.2
    # Empty = OpenAI. Set to use any OpenAI-compatible provider (Groq, Gemini, Ollama...).
    llm_base_url: str = ""

    # Storage
    database_url: str = "sqlite:///./support.db"
    chroma_dir: str = "./chroma_store"

    # Security
    jwt_secret: str = "dev-only-secret-change-me"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60
    internal_api_key: str = "dev-internal-key"

    # Limits
    rate_limit_per_minute: int = 30
    login_rate_limit_per_minute: int = 10
    max_message_length: int = 1000
    history_window: int = 10
    pending_action_ttl_minutes: int = 10

    # External (mock) APIs
    use_inprocess_mock_apis: bool = True
    order_api_base_url: str = "http://localhost:8000/mock"
    external_api_timeout_seconds: float = 5.0

    # --- Text-to-speech -----------------------------------------------------------
    tts_provider: str = "edge"  # edge (free) | openai (paid) | none
    tts_default_voice: str = "en-IN-NeerjaNeural"
    tts_openai_model: str = "tts-1"
    tts_timeout_seconds: float = 20.0
    tts_max_chars: int = 1000
    audio_dir: str = "./audio_cache"
    audio_ttl_minutes: int = 30

    # --- Support tickets and notification calls -------------------------------------
    support_phone: str = ""  # the support person's number, E.164 (e.g. +919876543210)
    call_enabled: bool = True
    call_provider: str = "log"  # log (free, simulated) | twilio
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""
    public_base_url: str = ""  # public URL of this API; needed only for Twilio status webhooks
    call_min_priority: str = "HIGH"  # LOW | MEDIUM | HIGH | CRITICAL
    call_bypass_hours_priorities: str = "CRITICAL"  # comma list that may call outside calling hours
    call_hours_start: str = "09:00"  # HH:MM in DISPLAY_TIMEZONE; start == end means any time
    call_hours_end: str = "21:00"
    call_max_attempts: int = 3
    call_retry_interval_seconds: int = 120
    call_min_interval_minutes: int = 15  # never re-call the same ticket sooner than this
    call_background: bool = True  # run calls in a background thread
    notify_email_to: str = ""  # fallback e-mail (optional)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""

    # --- Support agents (staff) -------------------------------------------------------
    admin_api_key: str = ""  # empty = the X-Admin-Key header is disabled
    seed_agent_email: str = "agent@shopease.example"
    seed_agent_password: str = "agent12345"

    @property
    def llm_enabled(self) -> bool:
        key = (self.openai_api_key or "").strip()
        return bool(key) and not key.lower().startswith("your-")

    @property
    def openai_embeddings(self) -> bool:
        """OpenAI embeddings only when talking to OpenAI itself; other providers use local embeddings."""
        return self.llm_enabled and not self.llm_base_url.strip()


@lru_cache
def get_settings() -> Settings:
    """Cached so the .env file is parsed only once."""
    return Settings()
