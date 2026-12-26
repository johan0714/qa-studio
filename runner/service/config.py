"""Configuración del servicio Runner independiente.

Separación explícita de conceptos (entorno de aplicación vs infraestructura CI):
- El entorno de aplicación del runner se controla exclusivamente con `QA_RUNNER_ENV`
  (`development`, `staging`, `production`, `test`).
- GitHub Actions inyecta `RUNNER_ENVIRONMENT=github-hosted` / `self-hosted` para
  describir el tipo de infraestructura del worker de CI; esa variable NUNCA debe
  mezclarse con el entorno de aplicación ni sobrescribir `qa_runner_env`.
"""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

RunnerAppEnvironment = Literal["development", "staging", "production", "test"]
_PLACEHOLDER_MARKERS = ("replace-with", "change-in-production", "changeme")


class RunnerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    qa_runner_env: RunnerAppEnvironment = "development"
    runner_api_token: str = ""
    runner_runtime: Literal["gvisor", "firecracker", "kata"] = "gvisor"
    runner_allowed_images: str = "qa-studio-runner:base"
    runner_max_concurrent_sandboxes: int = 4
    runner_max_workspace_bytes: int = 50 * 1024 * 1024  # 50 MB
    runner_default_job_timeout: int = 120
    runner_max_job_timeout: int = 3600
    runner_capability_cache_ttl_seconds: int = 60

    @property
    def runner_environment(self) -> RunnerAppEnvironment:
        """Alias de solo lectura hacia el entorno de aplicación (`qa_runner_env`)."""
        return self.qa_runner_env

    @property
    def allowed_image_set(self) -> frozenset[str]:
        return frozenset(
            item.strip() for item in self.runner_allowed_images.split(",") if item.strip()
        )

    def validate_security(self) -> None:
        token = self.runner_api_token.strip()
        if self.qa_runner_env == "production":
            if len(token) < 32 or any(marker in token.lower() for marker in _PLACEHOLDER_MARKERS):
                raise RuntimeError(
                    "Configuración insegura del runner: RUNNER_API_TOKEN debe ser un secreto "
                    "aleatorio de al menos 32 caracteres en producción."
                )
            if not self.allowed_image_set:
                raise RuntimeError(
                    "Configuración insegura del runner: RUNNER_ALLOWED_IMAGES no puede estar vacía."
                )


@lru_cache
def get_runner_settings() -> RunnerSettings:
    settings = RunnerSettings()
    settings.validate_security()
    return settings
