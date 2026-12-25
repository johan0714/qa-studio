from dataclasses import dataclass
from typing import Protocol

from app.core.config import get_settings


@dataclass(frozen=True)
class AIProviderStatus:
    provider: str
    model: str
    configured: bool
    requires_explicit_consent: bool = True
    treats_repo_as_untrusted_data: bool = True


class AIProvider(Protocol):
    name: str

    def is_configured(self) -> bool: ...


class ConfigurableAIProvider:
    """Adaptador agnóstico intercambiable por configuración (disabled|gemini|openai|anthropic|ollama)."""

    def __init__(self) -> None:
        settings = get_settings()
        self.name = settings.ai_provider
        self.model = settings.ai_model
        self._api_key = settings.ai_api_key

    def is_configured(self) -> bool:
        if self.name == "disabled":
            return False
        if self.name == "ollama":
            return bool(self.model)
        return bool(self._api_key)

    def status(self) -> AIProviderStatus:
        return AIProviderStatus(
            provider=self.name,
            model=self.model,
            configured=self.is_configured(),
        )
