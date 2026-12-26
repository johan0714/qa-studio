"""Autenticación interna obligatoria entre el plano de control (backend) y el runner."""

import hmac
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from runner.service.config import get_runner_settings

_bearer = HTTPBearer(auto_error=False)


def require_runner_auth(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    """Exige Bearer RUNNER_API_TOKEN válido con comparación en tiempo constante (fail-closed)."""
    settings = get_runner_settings()
    expected = settings.runner_api_token.strip()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Runner bloqueado (fail-closed): RUNNER_API_TOKEN no está configurado.",
        )
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Autenticación de runner requerida.",
        )
    if not hmac.compare_digest(credentials.credentials.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Token de autenticación del runner inválido.",
        )
