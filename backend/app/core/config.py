from functools import lru_cache
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "QA Studio"
    environment: Literal["development", "staging", "production", "test"] = "development"
    debug: bool = False

    # Seguridad y cifrado
    secret_key: str = "dev-insecure-secret-key-change-in-production-min-32"
    fernet_encryption_key: str = ""
    bootstrap_token: str = ""
    access_token_expire_minutes: int = 60

    # Base de datos
    database_url: str = "sqlite:///./qa_studio_dev.db"

    # Redis / Celery
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"

    # Almacenamiento de evidencias
    evidence_storage_backend: Literal["local", "s3"] = "local"
    evidence_local_dir: str = "./storage/evidences"

    # Aislamiento del runner independiente (Sección 13 — Control Plane -> Data Plane)
    runner_url: str = ""
    runner_api_token: str = ""
    runner_timeout_seconds: int = 120
    runner_verify_tls: bool = True
    sandbox_runtime: Literal["gvisor", "firecracker", "kata"] = "gvisor"
    allow_unsandboxed_dev_runner: bool = False
    sandbox_default_cpu_limit: str = "1.0"
    sandbox_default_memory_mb: int = 1024
    sandbox_default_timeout_seconds: int = 600

    # GitHub App
    github_app_id: str = ""
    github_app_private_key_path: str = ""
    github_webhook_secret: str = ""

    # Proveedor de IA
    ai_provider: Literal["disabled", "gemini", "openai", "anthropic", "ollama"] = "disabled"
    ai_api_key: str = ""
    ai_model: str = ""

    # CORS
    cors_origins: str = "http://localhost:5173,http://localhost:5199"

    @field_validator("cors_origins")
    @classmethod
    def strip_origins(cls, value: str) -> str:
        return value.strip()

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def validate_production_safety(self) -> None:
        if self.environment == "production":
            if self.allow_unsandboxed_dev_runner:
                raise RuntimeError(
                    "Configuración insegura: ALLOW_UNSANDBOXED_DEV_RUNNER no puede estar "
                    "habilitado en producción."
                )
            if "change-in-production" in self.secret_key or len(self.secret_key) < 32:
                raise RuntimeError(
                    "Configuración insegura: SECRET_KEY debe ser un valor aleatorio >= 32 caracteres."
                )
            if not self.fernet_encryption_key:
                raise RuntimeError(
                    "Configuración insegura: FERNET_ENCRYPTION_KEY es obligatoria en producción."
                )
            if not self.runner_url:
                raise RuntimeError(
                    "Configuración insegura: RUNNER_URL es obligatoria en producción."
                )
            if "change-in-production" in self.runner_api_token or len(self.runner_api_token) < 32:
                raise RuntimeError(
                    "Configuración insegura: RUNNER_API_TOKEN debe ser un secreto aleatorio >= 32 caracteres."
                )


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.validate_production_safety()
    return settings
