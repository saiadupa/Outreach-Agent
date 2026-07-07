"""Application configuration loaded from environment / .env.

.env lookup order (later overrides):
  1. ~/.outreach_agent/.env   (global defaults)
  2. ./.env               (per-project override)
"""
from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from outreach_agent.paths import db_path, existing_env_files, out_dir as _home_out


_ENV_FILES = tuple(str(p) for p in existing_env_files())
_DB_DEFAULT = f"sqlite:///{db_path().as_posix()}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_FILES or ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_prefix="",
    )

    # ---- Anthropic ----
    anthropic_api_key: str = Field(default="", alias="ANTHROPIC_API_KEY")
    model: str = Field(default="claude-sonnet-4-5-20250929", alias="OUTREACH_AGENT_MODEL")
    daily_budget_usd: float = Field(default=3.0, alias="OUTREACH_AGENT_DAILY_BUDGET_USD")
    tick_minutes: int = Field(default=15, alias="OUTREACH_AGENT_TICK_MINUTES")
    batch_size: int = Field(default=20, alias="OUTREACH_AGENT_BATCH_SIZE")

    # ---- Storage ----
    db_url: str = Field(default=_DB_DEFAULT, alias="OUTREACH_AGENT_DB_URL")

    # ---- Thresholds ----
    verified_threshold: int = Field(default=70, alias="OUTREACH_AGENT_VERIFIED_THRESHOLD")
    high_conf_threshold: int = Field(default=85, alias="OUTREACH_AGENT_HIGH_CONF_THRESHOLD")

    # ---- Optional API keys ----
    google_places_key: str = Field(default="", alias="GOOGLE_PLACES_KEY")
    google_safe_browsing_key: str = Field(default="", alias="GOOGLE_SAFE_BROWSING_KEY")
    hibp_key: str = Field(default="", alias="HIBP_KEY")
    # Brave Search API — free 2000 queries/month, hugely improves discovery.
    # Sign up: https://api.search.brave.com/
    brave_api_key: str = Field(default="", alias="BRAVE_API_KEY")

    # ---- LLM provider ----
    # 'anthropic' (default — direct Claude) or 'hermes' (Nous Research's
    # OpenAI-compatible Hermes Agent endpoint).
    llm_provider: str = Field(default="anthropic", alias="OUTREACH_AGENT_LLM_PROVIDER")
    hermes_base_url: str = Field(default="http://127.0.0.1:8642", alias="HERMES_BASE_URL")
    hermes_api_key: str = Field(default="", alias="HERMES_API_KEY")
    hermes_model: str = Field(default="hermes-agent", alias="HERMES_MODEL")

    # ---- Behavior ----
    smtp_probe_enabled: bool = Field(default=True, alias="OUTREACH_AGENT_SMTP_PROBE_ENABLED")
    smtp_probe_from: str = Field(default="noreply@example.com", alias="OUTREACH_AGENT_SMTP_PROBE_FROM")
    user_agent: str = Field(
        default="OutreachAgentBot/0.1 (+https://github.com/outreach-agent)",
        alias="OUTREACH_AGENT_USER_AGENT",
    )
    default_region: str = Field(default="US", alias="OUTREACH_AGENT_DEFAULT_REGION")
    log_level: str = Field(default="INFO", alias="OUTREACH_AGENT_LOG_LEVEL")

    # ---- Derived paths ----
    @property
    def project_root(self) -> Path:
        """Source-tree root — only relevant during development."""
        return Path(__file__).resolve().parent.parent

    @property
    def out_dir(self) -> Path:
        from outreach_agent.paths import out_dir
        return out_dir()

    @property
    def data_dir(self) -> Path:
        from outreach_agent.paths import data_dir
        return data_dir()

    @property
    def home_dir(self) -> Path:
        from outreach_agent.paths import outreach_agent_home
        return outreach_agent_home()


settings = Settings()
