"""Adaptador para aplicaciones Node.js / TypeScript (React, Vite, Next.js, Express/NestJS)."""

from app.db.models import ProjectBusinessRule, TestRunnerType
from app.modules.engine.adapters.base import (
    DiscoveredFunctionality,
    PlannedTestCase,
    is_runnable_test_file,
    is_test_file,
    match_specific_test_files,
)


class NodeWebAdapter:
    name = "node_web"

    def matches(self, files: list[str]) -> bool:
        basenames = {f.replace("\\", "/").rsplit("/", 1)[-1].lower() for f in files}
        has_python = bool({"pyproject.toml", "requirements.txt", "manage.py"} & basenames)
        return "package.json" in basenames and not has_python

    def analyze_architecture(self, files: list[str]) -> dict:
        normalized = [f.replace("\\", "/") for f in files]
        source_files = [f for f in normalized if not is_test_file(f)]
        api_routes = [
            f
            for f in source_files
            if f.endswith((".ts", ".js"))
            and any(k in f.lower() for k in ("routes/", "controllers/", "/api/", "server."))
        ]
        pages = [
            f
            for f in source_files
            if f.endswith((".tsx", ".jsx"))
            and any(k in f.lower() for k in ("pages/", "app/", "views/", "features/", "app.tsx"))
        ]
        tests = [f for f in normalized if is_runnable_test_file(f)]
        return {
            "adapter": self.name,
            "total_files": len(normalized),
            "backend_routers_or_views": api_routes[:50],
            "frontend_views": pages[:50],
            "existing_test_files": tests[:50],
        }

    def discover_functionalities(
        self,
        files: list[str],
        critical_keywords: tuple[str, ...] = (),
    ) -> list[DiscoveredFunctionality]:
        arch = self.analyze_architecture(files)
        discovered: list[DiscoveredFunctionality] = []
        seen: set[tuple[str, str]] = set()
        lowered_crit = tuple(k.lower() for k in critical_keywords if k.strip())

        def _add(
            module: str,
            name: str,
            description: str,
            default_critical: bool = False,
            specific_test_targets: tuple[str, ...] = (),
        ) -> None:
            key = (module, name)
            if key in seen:
                return
            seen.add(key)
            hay = f"{module} {name} {description}".lower()
            is_crit = default_critical or any(k in hay for k in lowered_crit)
            discovered.append(
                DiscoveredFunctionality(
                    module=module,
                    name=name,
                    description=description,
                    is_critical=is_crit,
                    specific_test_targets=specific_test_targets,
                )
            )

        existing_tests = arch["existing_test_files"]
        js_exts = (".ts", ".tsx", ".js", ".jsx")
        for path in arch["backend_routers_or_views"]:
            parts = path.split("/")
            module = parts[-2] if len(parts) >= 2 else "api"
            stem = parts[-1].rsplit(".", 1)[0]
            matched_tests = match_specific_test_files(
                module, stem, existing_tests, allowed_extensions=js_exts
            )
            _add(
                module=module,
                name=f"API {module}/{stem}",
                description=f"Ruta o controlador Node/TS detectado en código ({path}).",
                default_critical="auth" in path.lower() or stem in {"index", "server"},
                specific_test_targets=matched_tests,
            )

        for path in arch["frontend_views"]:
            parts = path.split("/")
            module = parts[-2] if len(parts) >= 2 else "ui"
            stem = parts[-1].rsplit(".", 1)[0]
            matched_tests = match_specific_test_files(
                module, stem, existing_tests, allowed_extensions=js_exts
            )
            _add(
                module=module,
                name=f"UI {stem}",
                description=f"Vista React/Next detectada en código ({path}).",
                default_critical=stem.lower() in {"app", "page", "index"},
                specific_test_targets=matched_tests,
            )

        if not discovered:
            _add(
                module="core",
                name="Arranque y renderizado base",
                description="Verificación mínima de aplicación Node/JS.",
                default_critical=True,
            )

        return discovered

    def build_test_plan(
        self,
        functionalities: list[DiscoveredFunctionality],
        business_rules: list[ProjectBusinessRule],
    ) -> list[PlannedTestCase]:
        plan: list[PlannedTestCase] = []
        needs_global_api = False
        needs_global_playwright = False

        for fn in functionalities:
            is_ui = fn.name.startswith("UI ")
            runner = TestRunnerType.playwright if is_ui else TestRunnerType.api
            if fn.specific_test_targets:
                target_path = fn.specific_test_targets[0]
                plan.append(
                    PlannedTestCase(
                        functionality_name=fn.name,
                        category="normal",
                        title=f"[Específica] Verificar {fn.name} ({target_path})",
                        preconditions="Entorno Node aislado activo.",
                        inputs={
                            "scope": "functionality",
                            "module": fn.module,
                            "target_test_path": target_path,
                        },
                        expected_result=f"La prueba específica '{target_path}' aprueba para {fn.name}.",
                        runner_type=runner,
                    )
                )
            elif is_ui:
                needs_global_playwright = True
            else:
                needs_global_api = True

        if needs_global_api:
            plan.append(
                PlannedTestCase(
                    functionality_name="",
                    category="normal",
                    title="[Suite global] Ejecutar suite API del repositorio",
                    preconditions="Entorno Node aislado activo.",
                    inputs={"scope": "global"},
                    expected_result="Suite global API aprobada (resultado global; no marca funciones individuales).",
                    runner_type=TestRunnerType.api,
                )
            )
        if needs_global_playwright:
            plan.append(
                PlannedTestCase(
                    functionality_name="",
                    category="normal",
                    title="[Suite global] Ejecutar suite Playwright de interfaz",
                    preconditions="Entorno Node aislado activo.",
                    inputs={"scope": "global"},
                    expected_result="Suite global Playwright aprobada (resultado global; no marca funciones individuales).",
                    runner_type=TestRunnerType.playwright,
                )
            )

        for rule in business_rules:
            plan.append(
                PlannedTestCase(
                    functionality_name=f"Regla [{rule.module}]",
                    category="boundary",
                    title=f"[Regla de negocio] {rule.description[:180]}",
                    preconditions="Regla de negocio confirmada por el usuario.",
                    inputs={
                        "business_rule_id": str(rule.id),
                        "module": rule.module,
                        "is_critical": bool(rule.is_critical),
                    },
                    expected_result=rule.expected_behavior,
                    requires_rule_confirmation=not rule.confirmed_by_user,
                    rule_confirmed=rule.confirmed_by_user,
                    runner_type=TestRunnerType.api,
                )
            )
        return plan
