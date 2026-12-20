from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    database_url: str = "postgresql+asyncpg://citizen:citizen@127.0.0.1:55432/citizen"
    llm_api_key: SecretStr = SecretStr("")
    embedding_api_key: SecretStr = SecretStr("")
    llm_model: str = "openai/gpt-oss-120b"
    embedding_model: str = "Qwen/Qwen3-Embedding-0.6B"
    cloud_base_url: str = "https://foundation-models.api.cloud.ru/v1"
    cloud_parallelism: int = Field(default=18, ge=1, le=18)
    cloud_ledger_file: Path | None = None
    cloud_timeout: float = Field(default=25, gt=0, le=60)
    worker_parallelism: int = Field(default=12, ge=1, le=48)
    max_pending: int = Field(default=120, ge=1)
    job_timeout: int = Field(default=90, ge=5)
    operator_file: Path = Path("var/operator_password")
    secure_cookie: bool = False

    @property
    def demo(self) -> bool:
        return not (self.llm_api_key and self.embedding_api_key)


settings = Settings()
