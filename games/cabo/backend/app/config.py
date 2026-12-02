from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field


class Setting(BaseSettings):
    database_url: str
    test_database_url: str
    sql_echo: bool = True
    allowed_origins: list[str] = [
        "http://localhost:5173",
        "http://localhost:8000",
    ]

    hub_verify_url: str = "http://127.0.0.1:4322/v1/internal/sessions/verify"
    hub_service_key: str = ""
    hub_identity_cache_seconds: int = Field(
        default=60,
        gt=0,
        le=60
    )

    game_timeout_poll_interval_seconds: float = Field(
        default=0.5,
        gt=0
    )
    game_timeout_batch_size: int = Field(
        default=100,
        gt=0
    )
    room_offline_dissolve_seconds: int = Field(
        default=600,
        gt=0
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

settings = Setting()
