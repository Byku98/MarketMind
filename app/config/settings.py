"""Typed settings (roadmap 1.4).

Bootstrap settings come from the environment only (env var > .env file >
default). Secret values used at runtime resolve through SecretsService.get()
which applies the full precedence: env var > secrets DB (ADR 0004).
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", case_sensitive=True, extra="ignore")

    # --- APP_* ---
    env: str = Field("local", validation_alias="APP_ENV")
    db_path: Path = Field(Path("data/marketmind.db"), validation_alias="APP_DB_PATH")
    admin_password: str = Field(validation_alias="APP_ADMIN_PASSWORD")  # required

    # --- master key (no prefix, ADR 0004) ---
    master_key: str = Field(validation_alias="SECRET_MASTER_KEY")  # required

    # --- LLM_* (optional until Phase 3; model-per-task via Q12/Q13) ---
    llm_provider: str | None = Field(None, validation_alias="LLM_PROVIDER")
    llm_base_url: str | None = Field(None, validation_alias="LLM_BASE_URL")
    llm_api_key: str | None = Field(None, validation_alias="LLM_API_KEY")
    llm_model_triage: str | None = Field(None, validation_alias="LLM_MODEL_TRIAGE")
    llm_model_summary: str | None = Field(None, validation_alias="LLM_MODEL_SUMMARY")
    llm_model_synth: str | None = Field(None, validation_alias="LLM_MODEL_SYNTH")
    llm_price_input_per_mtok: str | None = Field(
        None, validation_alias="LLM_PRICE_INPUT_PER_MTOK"
    )
    llm_price_output_per_mtok: str | None = Field(
        None, validation_alias="LLM_PRICE_OUTPUT_PER_MTOK"
    )

    # --- DISCORD_* / source keys (optional until their phases; resolve via
    #     secrets service at read time so the DB can override the env) ---
    discord_application_id: str | None = Field(
        None, validation_alias="DISCORD_APPLICATION_ID"
    )
    discord_daily_briefing_webhook: str | None = Field(
        None, validation_alias="DISCORD_DAILY_BRIEFING_WEBHOOK"
    )
    discord_bot_token: str | None = Field(None, validation_alias="DISCORD_BOT_TOKEN")
    discord_public_key: str | None = Field(None, validation_alias="DISCORD_PUBLIC_KEY")
    discord_owner_role_id: str | None = Field(
        None, validation_alias="DISCORD_OWNER_ROLE_ID"
    )
    discord_guild_id: str | None = Field(None, validation_alias="DISCORD_GUILD_ID")
    discord_channel_routes: str | None = Field(
        None, validation_alias="DISCORD_CHANNEL_ROUTES"
    )
    myfund_api_key: str | None = Field(None, validation_alias="MYFUND_API_KEY")


def load_settings(env_file: str | Path | None = ".env") -> Settings:
    """Load settings; on missing required keys raise ONE error listing all."""
    try:
        return Settings(_env_file=env_file)
    except ValidationError as exc:
        missing = [
            str(err["loc"][0])
            for err in exc.errors()
            if err["type"] == "missing"
        ]
        raise RuntimeError(
            "Missing required configuration keys: " + ", ".join(sorted(missing))
        ) from exc
