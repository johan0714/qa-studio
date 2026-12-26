"""Configuración de pytest para las pruebas del servicio Runner."""

import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "gvisor_integration: pruebas reales contra Docker + gVisor (runsc), nunca simuladas.",
    )
