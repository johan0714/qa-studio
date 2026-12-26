import re
from dataclasses import dataclass, field
from typing import Protocol

from app.db.models import ProjectBusinessRule, TestRunnerType

_GENERIC_NAME_TOKENS = {
    "app",
    "src",
    "api",
    "backend",
    "frontend",
    "router",
    "routes",
    "route",
    "views",
    "view",
    "endpoints",
    "endpoint",
    "controller",
    "controllers",
    "main",
    "index",
    "server",
    "page",
    "pages",
    "component",
    "components",
    "feature",
    "features",
    "core",
    "general",
    "common",
    "shared",
    "utils",
    "test",
    "tests",
    "spec",
    "specs",
    "e2e",
    "unit",
    "integration",
    "py",
    "ts",
    "tsx",
    "js",
    "jsx",
}


def _extract_specific_tokens(*raw_parts: str) -> set[str]:
    tokens: set[str] = set()
    for part in raw_parts:
        for tok in re.split(r"[^a-zA-Z0-9]+", part.lower()):
            if len(tok) >= 3 and tok not in _GENERIC_NAME_TOKENS:
                tokens.add(tok)
    return tokens


def match_specific_test_files(
    module: str,
    stem: str,
    existing_test_files: list[str],
    allowed_extensions: tuple[str, ...],
) -> tuple[str, ...]:
    """Empareja solo archivos de prueba que apunten explícitamente al módulo/recurso de la función."""
    fn_tokens = _extract_specific_tokens(module, stem)
    if not fn_tokens:
        return ()

    matched: list[str] = []
    for raw_path in existing_test_files:
        norm = raw_path.replace("\\", "/")
        lower_norm = norm.lower()
        if not lower_norm.endswith(allowed_extensions):
            continue
        parts = norm.split("/")
        basename = parts[-1]
        parent = parts[-2] if len(parts) >= 2 else ""
        test_tokens = _extract_specific_tokens(basename, parent)
        if fn_tokens & test_tokens:
            matched.append(norm)
    return tuple(matched)


@dataclass(frozen=True)
class DiscoveredFunctionality:
    module: str
    name: str
    description: str
    is_critical: bool = False
    specific_test_targets: tuple[str, ...] = ()


@dataclass(frozen=True)
class PlannedTestCase:
    functionality_name: str
    category: str  # normal | negative | boundary
    title: str
    preconditions: str
    inputs: dict = field(default_factory=dict)
    expected_result: str = ""
    requires_rule_confirmation: bool = False
    rule_confirmed: bool = True
    runner_type: TestRunnerType = TestRunnerType.pytest


class StackAdapter(Protocol):
    name: str

    def matches(self, files: list[str]) -> bool: ...

    def analyze_architecture(self, files: list[str]) -> dict: ...

    def discover_functionalities(
        self,
        files: list[str],
        critical_keywords: tuple[str, ...] = (),
    ) -> list[DiscoveredFunctionality]: ...

    def build_test_plan(
        self,
        functionalities: list[DiscoveredFunctionality],
        business_rules: list[ProjectBusinessRule],
    ) -> list[PlannedTestCase]: ...
