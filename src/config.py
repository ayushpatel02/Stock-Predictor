"""Settings loaded from .env or environment."""
from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    llm_provider: str = Field(default="anthropic")
    llm_model: str = Field(default="claude-opus-4-7")
    anthropic_api_key: str = Field(default="")
    openai_api_key: str = Field(default="")
    google_api_key: str = Field(default="")

    data_dir: Path = Field(default=Path("data"))
    duckdb_path: Path = Field(default=Path("data/store.duckdb"))
    llm_cache_dir: Path = Field(default=Path("data/llm_cache"))

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def parsed_dir(self) -> Path:
        return self.data_dir / "parsed"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"


settings = Settings()
