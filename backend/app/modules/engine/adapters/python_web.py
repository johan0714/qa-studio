"""Adaptador inicial del MVP para aplicaciones Python Web/API (opcionalmente con frontend React/Vite)."""

from app.db.models import ProjectBusinessRule, TestRunnerType
from app.modules.engine.adapters.base import DiscoveredFunctionality, PlannedTestCase


class PythonWebAdapter:
    name = "python_web"

    def matches(self, files: list[str]) -> bool:
        basenames = {f.replace("\\", "/").rsplit("/", 1)[-1].lower() for f in files}
        return bool({"pyproject.toml", "requirements.txt", "manage.py", "setup.py"} & basenames)

    def analyze_architecture(self, files: list[str]) -> dict:
        normalized = [f.replace("\\", "/") for f in files]
        routers = [
            f
            for f in normalized
            if f.endswith(".py")
            and any(k in f.lower() for k in ("router", "routes", "views", "endpoints", "main.py"))
        ]
        models = [
            f
            for f in normalized
            if f.endswith(".py") and any(k in f.lower() for k in ("model", "schema", "migration"))
        ]
        frontend_pages = [
            f
            for f in normalized
            if f.endswith((".tsx", ".jsx"))
            and any(k in f.lower() for k in ("page", "view", "app.tsx", "features/"))
        ]
        existing_tests = [
            f
            for f in normalized
            if "/tests/" in f.lower()
            or f.lower().startswith("tests/")
            or f.lower().endswith(("_test.py", ".spec.ts", ".test.tsx"))
        ]
        return {
            "adapter": self.name,
            "total_files": len(normalized),
            "backend_routers_or_views": routers[:50],
            "data_models_or_schemas": models[:50],
            "frontend_views": frontend_pages[:50],
            "existing_test_files": existing_tests[:50],
        }

    def discover_functionalities(
        self,
        files: list[str],
        critical_keywords: tuple[str, ...] = (),
    ) -> list[DiscoveredFunctionality]:
        arch = self.analyze_architecture(files)
        discovered: list[DiscoveredFunctionality] = []
        seen: set[tuple[str, str]] = set()
        lowered_critical = tuple(k.lower() for k in critical_keywords if k.strip())

        def _add(module: str, name: str, description: str, default_critical: bool = False) -> None:
            key = (module, name)
            if key in seen:
                return
            seen.add(key)
            haystack = f"{module} {name} {description}".lower()
            is_crit = default_critical or any(k in haystack for k in lowered_critical)
            discovered.append(
                DiscoveredFunctionality(
                    module=module,
                    name=name,
                    description=description,
                    is_critical=is_crit,
                )
            )

        for path in arch["backend_routers_or_views"]:
            parts = path.split("/")
            module = parts[-2] if len(parts) >= 2 else "backend"
            stem = parts[-1].removesuffix(".py")
            is_auth = any(k in path.lower() for k in ("auth", "login", "security"))
            _add(
                module=module,
                name=f"API {module}/{stem}",
                description=f"Rutas/controlador detectado en código ({path}).",
                default_critical=is_auth or stem == "main",
            )

        for path in arch["frontend_views"]:
            parts = path.split("/")
            module = parts[-2] if len(parts) >= 2 else "frontend"
            stem = parts[-1].rsplit(".", 1)[0]
            _add(
                module=module,
                name=f"UI {stem}",
                description=f"Vista de interfaz detectada en código ({path}).",
                default_critical=stem.lower() == "app",
            )

        if not discovered:
            _add(
                module="core",
                name="Arranque y disponibilidad base",
                description="Verificación mínima cuando no se detectaron módulos explícitos.",
                default_critical=True,
            )

        return discovered

    def build_test_plan(
        self,
        functionalities: list[DiscoveredFunctionality],
        business_rules: list[ProjectBusinessRule],
    ) -> list[PlannedTestCase]:
        plan: list[PlannedTestCase] = []

        for fn in functionalities:
            is_ui = fn.name.startswith("UI ")
            runner = TestRunnerType.playwright if is_ui else TestRunnerType.pytest
            plan.append(
                PlannedTestCase(
                    functionality_name=fn.name,
                    category="normal",
                    title=f"[Normal] Verificar funcionamiento básico de {fn.name}",
                    preconditions="Entorno aislado activo y saludable.",
                    inputs={"module": fn.module},
                    expected_result="Respuesta válida sin errores de servidor ni consola.",
                    requires_rule_confirmation=False,
                    rule_confirmed=True,
                    runner_type=runner,
                )
            )
            plan.append(
                PlannedTestCase(
                    functionality_name=fn.name,
                    category="negative",
                    title=f"[Negativo] Entradas inválidas o vacías en {fn.name}",
                    preconditions="Entorno aislado activo.",
                    inputs={"invalid_payload": True},
                    expected_result="Validación controlada (HTTP 4xx o mensaje claro) sin corrupción de datos.",
                    requires_rule_confirmation=False,
                    rule_confirmed=True,
                    runner_type=TestRunnerType.api if not is_ui else TestRunnerType.playwright,
                )
            )

        for rule in business_rules:
            plan.append(
                PlannedTestCase(
                    functionality_name=f"Regla [{rule.module}]",
                    category="boundary",
                    title=f"[Regla de negocio] {rule.description[:180]}",
                    preconditions="Regla de negocio confirmada por el usuario.",
                    inputs={"business_rule_id": str(rule.id), "module": rule.module},
                    expected_result=rule.expected_behavior,
                    requires_rule_confirmation=not rule.confirmed_by_user,
                    rule_confirmed=rule.confirmed_by_user,
                    runner_type=TestRunnerType.api,
                )
            )

        return plan
