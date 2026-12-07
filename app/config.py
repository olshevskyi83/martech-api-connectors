import os
import subprocess
from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://connectors:connectors_local@db:5432/connectors"
    app_port: int = 3006
    admin_username: str = ""
    admin_password: str = ""
    token_encryption_key: str = ""

    warehouse_url: str = "http://host.docker.internal:3005"
    warehouse_admin_username: str = ""
    warehouse_admin_password: str = ""

    google_ads_client_id: str = ""
    google_ads_client_secret: str = ""
    google_ads_developer_token: str = ""
    google_ads_api_version: str = "v26"

    meta_app_id: str = ""
    meta_app_secret: str = ""
    meta_api_version: str = "v27.0"

    hubspot_client_id: str = ""
    hubspot_client_secret: str = ""
    pipedrive_client_id: str = ""
    pipedrive_client_secret: str = ""

    llm_api_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"

    sync_schedule_minutes: int = 60
    log_dir: str = "./logs"
    app_version: str = "1.0.0"

    @property
    def git_commit(self) -> str:
        env_commit = os.getenv("GIT_COMMIT", "").strip()
        if env_commit and env_commit != "unknown":
            return env_commit
        try:
            return subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL, text=True
            ).strip()
        except Exception:
            return "unknown"


@lru_cache
def get_settings() -> Settings:
    return Settings()
