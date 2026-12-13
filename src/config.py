from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", hide_input_in_errors=True
    )
    redis_url: str = "redis://localhost:6379/0"
    semantic_cache_threshold: float = Field(0.95, ge=0.0, le=1)
    openai_api_key: SecretStr = SecretStr("")
    model: str = "gpt-4o-mini"
    input_per_million: float = Field(0.15, ge=0)
    output_per_million: float = Field(0.60, ge=0)
    langfuse_host: str = "https://cloud.langfuse.com"
    langfuse_project_id: str = ""
    langfuse_secret_key: SecretStr = SecretStr("")
    langfuse_public_key: str = ""
    app_password: SecretStr = SecretStr("")

    @model_validator(mode="after")
    def validate_export(self):
        parts = [
            self.langfuse_public_key,
            self.langfuse_secret_key.get_secret_value(),
            self.langfuse_project_id,
        ]
        if any(parts) and (
            not all(parts) or not self.langfuse_host.startswith("https://")
        ):
            raise ValueError(
                "Configure both Langfuse keys, project ID and HTTPS host together"
            )
        return self
