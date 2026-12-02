from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="HUB_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "sqlite:///./hub.db"
    auto_create_tables: bool = True
    sql_echo: bool = False

    allowed_origins: list[str] = [
        "http://localhost:4321",
        "http://127.0.0.1:4321",
    ]
    default_return_url: str = "http://localhost:4321/index.html"

    cookie_name: str = "hub_session_token"
    cookie_domain: str | None = None
    cookie_secure: bool = False
    session_idle_timeout_seconds: int = Field(default=1800, gt=0)
    session_absolute_timeout_seconds: int = Field(default=604800, gt=0)

    verification_hmac_key: str = "dev-only-verification-key-change-me"
    verification_code_ttl_seconds: int = Field(default=600, gt=0)
    verification_resend_cooldown_seconds: int = Field(default=60, ge=0)
    verification_max_attempts: int = Field(default=5, gt=0)
    verification_ip_limit: int = Field(default=20, gt=0)
    verification_ip_window_seconds: int = Field(default=3600, gt=0)

    service_key_rotation_grace_seconds: int = Field(default=86400, ge=0)

    login_ip_limit: int = Field(default=10, gt=0)
    login_ip_window_seconds: int = Field(default=60, gt=0)
    login_email_limit: int = Field(default=10, gt=0)
    login_email_window_seconds: int = Field(default=300, gt=0)

    email_sender: str = "console"
    resend_api_key: str = ""
    resend_from: str = ""
    resend_api_url: str = "https://api.resend.com/emails"
    resend_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
