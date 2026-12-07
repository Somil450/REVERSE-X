"""Environment-validated configuration management for REVERSE-X."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables and `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "REVERSE-X"
    app_env: Literal["development", "test", "staging", "production"] = "development"
    debug: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["json", "console"] = "json"

    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )

    database_url: str = "sqlite+aiosqlite:///./reverse_x.db"
    database_sync_url: str = "sqlite:///./reverse_x.db"

    llm_provider: Literal["mock", "ollama", "openai", "anthropic", "google"] = "ollama"
    llm_model: str = "qwen2.5-coder:14b"
    ollama_base_url: str = "http://localhost:11434"
    openai_base_url: str = ""
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    google_api_key: str = ""

    allow_local_benchmark: bool = True
    default_max_pages: int = Field(default=50, ge=1, le=5000)
    default_max_actions: int = Field(default=150, ge=1, le=20000)
    default_max_depth: int = Field(default=5, ge=0, le=25)
    default_max_requests: int = Field(default=1500, ge=1, le=50000)
    default_max_duration_sec: int = Field(default=300, ge=5, le=7200)
    default_max_memory_mb: int = Field(default=2048, ge=128, le=16384)
    default_worker_concurrency: int = Field(default=2, ge=1, le=16)
    default_max_experiments: int = Field(default=40, ge=1, le=1000)
    default_max_llm_tokens: int = Field(default=100000, ge=0, le=10_000_000)
    default_max_repair_iterations: int = Field(default=5, ge=0, le=50)
    default_request_timeout_sec: float = Field(default=15.0, gt=0.5, le=120.0)

    generated_projects_dir: Path = Path("./generated_projects")
    artifacts_dir: Path = Path("./artifacts")

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        if not value or "://" not in value:
            raise ValueError("database_url must be a valid SQLAlchemy URL")
        return value

    def ensure_directories(self) -> None:
        """Create local runtime storage directories if they do not exist."""
        self.generated_projects_dir.mkdir(parents=True, exist_ok=True)
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
