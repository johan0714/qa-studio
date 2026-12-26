"""Configuración del servicio Runner independiente."""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class RunnerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    runner_environment: Literal["development", "staging", "production", "test"] = "development"
    runner_api_token: str = ""
    runner_runtime: Literal["gvisor", "firecracker", "kata"] = "gvisor"
    runner_allowed_images: str = "qa-studio-runner:base"
    runner_max_concurrent_sandboxes: int = 4
    runner_max_workspace_bytes: int = 50 * 1024 * 1024  # 50 MB
    runner_default_job_timeout: int = 120
    runner_max_job_timeout: int = 3600
    runner_capability_cache_ttl_seconds: int = 60

    @property
    def allowed_image_set(self) -> frozenset[str]:
        return frozenset(
            item.strip() for item in self.runner_allowed_images.split(",") if item.strip()
        )

    def validate_security(self) -> None:
        if self.runner_environment == "production" and len(self.runner_api_token.strip()) < 32:
            raise RuntimeError(
                "Configuración insegura del runner: RUNNER_API_TOKEN debe tener al menos 32 caracteres en producción."
            )


@lru_cache
def get_runner_settings() -> RunnerSettings:
    settings = RunnerSettings()
    settings.validate_security()
    return settings
