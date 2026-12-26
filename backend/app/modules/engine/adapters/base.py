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
    "routers",
    "routes",
    "route",
    "views",
    "view",
    "endpoints",
    "endpoint",
    "controller",
    "controllers",
    "handler",
    "handlers",
    "service",
    "services",
    "module",
    "modules",
    "model",
    "models",
    "schema",
    "schemas",
    "blueprint",
    "blueprints",
    "resource",
    "resources",
    "main",
    "index",
    "server",
    "client",
    "web",
    "http",
    "rest",
    "page",
    "pages",
    "screen",
    "screens",
    "layout",
    "layouts",
    "component",
    "components",
    "container",
    "containers",
    "widget",
    "widgets",
    "feature",
    "features",
    "hook",
    "hooks",
    "store",
    "state",
    "core",
    "base",
    "default",
    "general",
    "common",
    "shared",
    "utils",
    "helper",
    "helpers",
    "lib",
    "pkg",
    "internal",
    "domain",
    "infra",
    "infrastructure",
    "application",
    "presentation",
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

_TEST_DIR_SEGMENTS = {
    "test",
    "tests",
    "__tests__",
    "spec",
    "specs",
    "e2e",
    "cypress",
    "playwright",
}

_TEST_FILE_SUFFIXES = (
    "_test.py",
    ".test.ts",
    ".test.tsx",
    ".test.js",
    ".test.jsx",
    ".spec.ts",
    ".spec.tsx",
    ".spec.js",
    ".spec.jsx",
)


def is_test_file(path: str) -> bool:
    """Detecta si una ruta corresponde a un archivo de prueba (para excluirla de funcionalidades)."""
    norm = path.replace("\\", "/").lower()
    parts = [p for p in norm.split("/") if p]
    if not parts:
        return False
    basename = parts[-1]
    parent_dirs = set(parts[:-1])
    if parent_dirs & _TEST_DIR_SEGMENTS:
        return True
    if basename.startswith("test_") or basename == "conftest.py":
        return True
    return basename.endswith(_TEST_FILE_SUFFIXES)


def is_runnable_test_file(path: str) -> bool:
    """Devuelve True para archivos de prueba ejecutables (excluyendo helpers como conftest.py)."""
    norm = path.replace("\\", "/").lower()
    basename = norm.rsplit("/", 1)[-1]
    if basename in {"conftest.py", "__init__.py"}:
        return False
    return is_test_file(path)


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
    """Empareja solo archivos de prueba que apunten al archivo o recurso específico de la función.

    Nunca empareja por nombres de carpetas genéricas (como `routers`, `views`, `pages`, `modules`).
    Si el archivo fuente tiene nombre propio (ej. `orders.py`, `invoices.py`), exige coincidencia
    con ese recurso y no con la carpeta contenedora. Solo recurre al nombre de carpeta `module`
    cuando el archivo fuente tiene nombre genérico (ej. `orders/router.py`).
    """
    stem_tokens = _extract_specific_tokens(stem)
    fn_tokens = stem_tokens if stem_tokens else _extract_specific_tokens(module)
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
        file_tokens = _extract_specific_tokens(basename)
        test_tokens = file_tokens if file_tokens else _extract_specific_tokens(parent)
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
