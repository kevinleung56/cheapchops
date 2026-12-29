from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. All values can be overridden with CHEAPCHOP_* env vars."""

    database_url: str = "postgresql+psycopg://cheapchop:cheapchop@localhost:5432/cheapchop"
    raw_data_dir: Path = Path("data/raw")
    state_dir: Path = Path("data/state")
    config_dir: Path = Path("config")
    web_dir: Path = Path("web")
    schedule_timezone: str = "Australia/Sydney"
    stale_after_minutes: int = 30 * 60
    catalogue_compare_minutes: int = 7 * 24 * 60
    manual_freshness_days: int = 14
    fetch_min_delay_seconds: float = 1.5
    fetch_timeout_seconds: float = 30.0
    fetch_max_retries: int = 2
    api_token: str | None = None
    # In-process read cache for catalogue responses. Stale entries are served
    # immediately while one background thread refreshes them.
    read_cache_ttl_seconds: float = 300.0
    read_cache_max_entries: int = 256
    read_cache_warmer: bool = False
    read_cache_dir: Path | None = None
    # Comma-separated origins for a separately hosted PWA (e.g. https://cheapchop.pages.dev).
    # Empty means same-origin only; no CORS headers are sent.
    cors_origins: str = ""
    user_agent: str = (
        "cheapchop/0.1 (personal grocery catalogue; "
        "+https://github.com/kevinleung56/cheapchops)"
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="CHEAPCHOP_",
        extra="ignore",
    )

    @property
    def seed_path(self) -> Path:
        return self.config_dir / "seed" / "canonical_items.yml"

    @property
    def sources_path(self) -> Path:
        return self.config_dir / "sources.yml"

    @property
    def manual_prices_path(self) -> Path:
        return self.config_dir / "manual_prices.yml"

    @property
    def mappings_path(self) -> Path:
        return self.config_dir / "mappings.yml"

    @property
    def recipes_seed_path(self) -> Path:
        return self.config_dir / "seed" / "recipes.yml"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip().rstrip("/") for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
