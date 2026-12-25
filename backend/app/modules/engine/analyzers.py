"""Analizadores deterministas para F6 (Resistencia), F7 (Base de datos), F8 (Seguridad) y F10 (UX).

Opera sobre el árbol de archivos extraído del commit exacto (en solo lectura) para detectar
defectos reales y verificables con ruta de archivo y número de línea, sin inventar resultados.
"""

import ast
import os
import re
from dataclasses import dataclass
from pathlib import Path

from app.db.models import FindingKind, FindingSeverity

_SKIP_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    ".venv-linux",
    "venv",
    "dist",
    "build",
    "storage",
    ".pytest_cache",
    ".ruff_cache",
}


@dataclass(frozen=True)
class AnalyzerIssue:
    phase_number: int  # 6, 7, 8 o 10
    module: str
    functionality_name: str
    finding_kind: FindingKind
    severity: FindingSeverity
    title: str
    description: str
    expected_result: str
    actual_result: str
    repro_steps: str
    technical_log: str
    probable_cause: str
    suggested_fix: str


def _iter_source_files(root: Path, extensions: tuple[str, ...]) -> list[Path]:
    results: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".venv")
        ]
        for fname in filenames:
            path = Path(dirpath) / fname
            if path.suffix.lower() in extensions:
                results.append(path)
    return sorted(results)


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _module_from_rel(rel_path: str) -> str:
    parts = rel_path.split("/")
    for marker in ("modules", "features"):
        if marker in parts:
            idx = parts.index(marker)
            if idx + 1 < len(parts):
                return parts[idx + 1]
    return parts[-2] if len(parts) >= 2 else "general"


# ---------------------------------------------------------------------------
# FASE 6: Pruebas negativas, validaciones y resistencia
# ---------------------------------------------------------------------------


def analyze_f6_resilience(workspace: Path) -> list[AnalyzerIssue]:
    issues: list[AnalyzerIssue] = []

    for py_file in _iter_source_files(workspace, (".py",)):
        rel = _rel(workspace, py_file)
        if "/tests/" in f"/{rel}" or rel.startswith("tests/"):
            continue
        try:
            source = py_file.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(source, filename=rel)
        except SyntaxError:
            continue

        lines = source.splitlines()
        for node in ast.walk(tree):
            # 1. Silenciamiento de errores: except [Exception]: pass
            if (
                isinstance(node, ast.ExceptHandler)
                and len(node.body) == 1
                and isinstance(node.body[0], ast.Pass)
            ):
                exc_name = ast.unparse(node.type) if node.type is not None else "bare except"
                if exc_name in {"Exception", "BaseException", "bare except"}:
                    snippet = "\n".join(
                        f"L{ln}: {lines[ln - 1]}"
                        for ln in range(max(1, node.lineno - 1), min(len(lines), node.lineno + 2) + 1)
                    )
                    issues.append(
                        AnalyzerIssue(
                            phase_number=6,
                            module=_module_from_rel(rel),
                            functionality_name=f"Manejo de errores en {py_file.name}",
                            finding_kind=FindingKind.potential_risk,
                            severity=FindingSeverity.medium,
                            title=f"Excepción silenciada con pass en {rel}:{node.lineno}",
                            description=(
                                f"Se encontró un bloque `except {exc_name}: pass` que oculta fallas "
                                "en tiempo de ejecución sin registrar log ni informar al usuario."
                            ),
                            expected_result="Capturar excepciones específicas, registrar log estructurado o propagar error controlado.",
                            actual_result=f"Bloque silencioso `except {exc_name}: pass` en línea {node.lineno}.",
                            repro_steps=f"Inspeccionar {rel} alrededor de la línea {node.lineno}.",
                            technical_log=snippet,
                            probable_cause="Manejo genérico de errores para evitar excepciones visibles.",
                            suggested_fix="Capturar la excepción concreta (ej. ValueError/OSError) y registrar una advertencia o devolver error controlado.",
                        )
                    )

            # 2. Esquemas Pydantic con campos de monto/precio/cantidad/stock sin validación >= 0
            if isinstance(node, ast.ClassDef):
                base_names = {ast.unparse(b).split(".")[-1] for b in node.bases}
                if "BaseModel" in base_names and not node.name.endswith(("Out", "Response", "Read")):
                    for stmt in node.body:
                        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                            fname = stmt.target.id.lower()
                            type_str = ast.unparse(stmt.annotation).lower()
                            is_numeric = any(t in type_str for t in ("float", "int", "decimal"))
                            is_qty_or_money = any(
                                k in fname
                                for k in ("price", "amount", "total", "cost", "qty", "quantity", "stock", "discount")
                            )
                            if not (is_numeric and is_qty_or_money):
                                continue
                            has_field_bound = False
                            if stmt.value is not None:
                                val_src = ast.unparse(stmt.value)
                                if "Field(" in val_src and any(
                                    b in val_src for b in ("ge=", "gt=", "le=", "lt=")
                                ):
                                    has_field_bound = True
                            if not has_field_bound:
                                line_txt = lines[stmt.lineno - 1] if stmt.lineno <= len(lines) else ""
                                issues.append(
                                    AnalyzerIssue(
                                        phase_number=6,
                                        module=_module_from_rel(rel),
                                        functionality_name=f"Validación de entrada ({node.name}.{stmt.target.id})",
                                        finding_kind=FindingKind.potential_risk,
                                        severity=FindingSeverity.medium,
                                        title=f"Campo numérico sin límite mínimo: {node.name}.{stmt.target.id}",
                                        description=(
                                            f"El campo `{stmt.target.id}` del esquema `{node.name}` ({rel}:{stmt.lineno}) "
                                            "no define `Field(ge=0)` ni `Field(gt=0)`, lo que puede permitir valores negativos."
                                        ),
                                        expected_result="Validar límites numéricos en servidor (ej. `Field(ge=0)` o `gt=0`) devolviendo HTTP 422.",
                                        actual_result=f"Definición sin restricción: `{line_txt.strip()}`.",
                                        repro_steps=f"Enviar valor negativo (-10) en `{stmt.target.id}` a endpoints que usan `{node.name}`.",
                                        technical_log=f"{rel}:{stmt.lineno} -> {line_txt.strip()}",
                                        probable_cause="Falta restricción `Field(ge=0)` o validador Pydantic.",
                                        suggested_fix=f"Agregar `Field(ge=0)` (o `gt=0` según regla de negocio) en `{node.name}.{stmt.target.id}`.",
                                    )
                                )
                                break  # máximo 1 alerta por clase para no saturar

    return issues


# ---------------------------------------------------------------------------
# FASE 7: Integridad de Base de Datos
# ---------------------------------------------------------------------------

_FSTRING_SQL_RE = re.compile(r"""(?:execute|text)\s*\(\s*f["']""", re.IGNORECASE)


def analyze_f7_database(workspace: Path) -> list[AnalyzerIssue]:
    issues: list[AnalyzerIssue] = []

    for py_file in _iter_source_files(workspace, (".py",)):
        rel = _rel(workspace, py_file)
        if "/tests/" in f"/{rel}" or rel.startswith("tests/"):
            continue
        source = py_file.read_text(encoding="utf-8", errors="replace")
        lines = source.splitlines()

        # 1. SQL dinámico con f-string dentro de execute() o text()
        for idx, line in enumerate(lines, start=1):
            if _FSTRING_SQL_RE.search(line):
                issues.append(
                    AnalyzerIssue(
                        phase_number=7,
                        module=_module_from_rel(rel),
                        functionality_name=f"Consultas SQL en {py_file.name}",
                        finding_kind=FindingKind.confirmed_bug,
                        severity=FindingSeverity.critical,
                        title=f"Consulta SQL interpolada con f-string en {rel}:{idx}",
                        description="Se detectó una consulta SQL construida con f-string en lugar de parámetros enlazados.",
                        expected_result="Usar consultas parametrizadas (`text('... :param')` con diccionario de parámetros).",
                        actual_result=f"Línea {idx}: {line.strip()}",
                        repro_steps=f"Revisar {rel}:{idx}.",
                        technical_log=f"{rel}:{idx}: {line.strip()}",
                        probable_cause="Interpolación directa de variables en SQL.",
                        suggested_fix="Reemplazar por parámetros nombrados de SQLAlchemy (`:param`) o consultas ORM.",
                    )
                )

        # 2. db.commit() dentro de try sin db.rollback() en except
        try:
            tree = ast.parse(source, filename=rel)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Try):
                try_src = ast.unparse(node.body)
                if ".commit()" in try_src and node.handlers:
                    handlers_src = "\n".join(ast.unparse(h) for h in node.handlers)
                    if ".rollback()" not in handlers_src:
                        issues.append(
                            AnalyzerIssue(
                                phase_number=7,
                                module=_module_from_rel(rel),
                                functionality_name=f"Transacciones DB en {py_file.name}",
                                finding_kind=FindingKind.potential_risk,
                                severity=FindingSeverity.medium,
                                title=f"Bloque try/commit sin rollback en {rel}:{node.lineno}",
                                description=(
                                    f"En {rel}:{node.lineno} se ejecuta `.commit()` dentro de un `try`, "
                                    "pero el bloque `except` no invoca `.rollback()`, pudiendo dejar la sesión en estado inconsistente."
                                ),
                                expected_result="Ejecutar `db.rollback()` en el manejador de error tras fallo en transacción.",
                                actual_result="No se detectó `.rollback()` en los bloques `except`.",
                                repro_steps=f"Revisar manejo transaccional en {rel}:{node.lineno}.",
                                technical_log=f"{rel}:{node.lineno}: try con .commit() sin .rollback()",
                                probable_cause="Olvido de reversión explícita de transacción en caso de error.",
                                suggested_fix="Añadir `db.rollback()` dentro del bloque `except` antes de relanzar o devolver error.",
                            )
                        )

    return issues


# ---------------------------------------------------------------------------
# FASE 8: Seguridad de aplicación (secretos por defecto y endpoints sin auth)
# ---------------------------------------------------------------------------

_SECRET_FALLBACK_RE = re.compile(
    r"""(?:SECRET_KEY|JWT_SECRET|API_SECRET)\s*=\s*os\.(?:getenv|environ\.get)\([^)]+\)\s*(?:or|,)\s*["'_A-Za-z]""",
    re.IGNORECASE,
)


def analyze_f8_app_security(workspace: Path) -> list[AnalyzerIssue]:
    issues: list[AnalyzerIssue] = []

    for py_file in _iter_source_files(workspace, (".py",)):
        rel = _rel(workspace, py_file)
        if "/tests/" in f"/{rel}" or rel.startswith("tests/"):
            continue
        source = py_file.read_text(encoding="utf-8", errors="replace")
        lines = source.splitlines()

        # 1. Secreto JWT/firma con fallback quemado en código
        for idx, line in enumerate(lines, start=1):
            if _SECRET_FALLBACK_RE.search(line) and "test" not in rel.lower():
                issues.append(
                    AnalyzerIssue(
                        phase_number=8,
                        module=_module_from_rel(rel),
                        functionality_name="Gestión de claves criptográficas / JWT",
                        finding_kind=FindingKind.confirmed_bug,
                        severity=FindingSeverity.high,
                        title=f"Clave secreta con valor fallback quemado en {rel}:{idx}",
                        description=(
                            f"En {rel}:{idx} la clave secreta usa un valor por defecto si falta la variable de entorno. "
                            "En producción esto permite falsificar tokens si la variable no se configura."
                        ),
                        expected_result="Exigir la variable de entorno obligatoriamente en producción y abortar el arranque si falta.",
                        actual_result=f"Fallback estático detectado en {rel}:{idx}.",
                        repro_steps=f"Iniciar la aplicación sin la variable de entorno definida y revisar {rel}:{idx}.",
                        technical_log=f"{rel}:{idx}: fallback estático de secreto detectado (valor omitido por seguridad).",
                        probable_cause="Valor por defecto añadido para facilitar desarrollo local sin guard de producción.",
                        suggested_fix="Lanzar error en arranque cuando ENVIRONMENT=production y la variable secreta esté vacía.",
                    )
                )

        # 2. Endpoints de routers FastAPI sensibles/mutantes sin dependencia de autenticación
        try:
            tree = ast.parse(source, filename=rel)
        except SyntaxError:
            continue

        router_has_global_auth = "dependencies=" in source and any(
            k in source.lower() for k in ("get_current_user", "require_", "auth", "verify_token")
        )
        if router_has_global_auth:
            continue

        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                dec_src = ast.unparse(dec)
                m = re.match(r"^(?:router|app)\.(get|post|put|patch|delete)\((.*)\)$", dec_src, re.DOTALL)
                if not m:
                    continue
                http_method = m.group(1).upper()
                route_args = m.group(2)
                path_match = re.search(r"""["']([^"']+)["']""", route_args)
                route_path = path_match.group(1) if path_match else ""

                # Excluir rutas explícitamente públicas (login, register, health, docs)
                low_path = route_path.lower()
                if any(pub in low_path for pub in ("login", "register", "health", "ping", "public", "webhook")):
                    continue

                is_sensitive = http_method in {"DELETE"} or any(
                    k in low_path for k in ("admin", "export", "config", "settings", "backup", "users")
                )
                if not is_sensitive:
                    continue

                fn_sig_src = ast.unparse(node.args)
                has_auth_dep = any(
                    k in fn_sig_src.lower()
                    for k in ("current_user", "require_", "auth", "token", "admin", "security", "oauth")
                )
                if not has_auth_dep:
                    issues.append(
                        AnalyzerIssue(
                            phase_number=8,
                            module=_module_from_rel(rel),
                            functionality_name=f"Autorización en {http_method} {route_path}",
                            finding_kind=FindingKind.potential_risk,
                            severity=FindingSeverity.high,
                            title=f"Endpoint sensible sin dependencia de autenticación visible: {http_method} {route_path}",
                            description=(
                                f"El endpoint `{http_method} {route_path}` ({rel}:{node.lineno}) no declara "
                                "dependencias de autenticación/autorización en su firma (verificar si hay middleware global)."
                            ),
                            expected_result="Requerir autenticación y verificación de rol explícita en endpoints sensibles o destructivos.",
                            actual_result=f"Función `{node.name}` sin `Depends(...)` de autenticación en {rel}:{node.lineno}.",
                            repro_steps=f"Invocar `{http_method} {route_path}` sin cabecera Authorization y comprobar si responde 401/403.",
                            technical_log=f"{rel}:{node.lineno} -> @{dec_src.splitlines()[0]} -> def {node.name}(...)",
                            probable_cause="Falta dependencia `Depends(get_current_user)` o `Depends(require_admin)`.",
                            suggested_fix="Proteger la ruta mediante dependencia explícita de autenticación/rol o verificar cobertura de middleware global.",
                        )
                    )

    return issues


# ---------------------------------------------------------------------------
# FASE 10: Experiencia de Usuario (UX) y Brechas Funcionales Reales
# ---------------------------------------------------------------------------

_DOWNLOAD_TEMPLATE_BTN_RE = re.compile(
    r"""(Descargar\s+Excel|Descargar\s+CSV|Descargar\s+inventario|Descargar\s+lista|Download\s+Excel)""",
    re.IGNORECASE,
)
_ALERT_CALL_RE = re.compile(r"""\b(?:window\.)?alert\s*\(""")
_DEAD_ONCLICK_RE = re.compile(r"""onClick\s*=\s*\{\s*\(\s*\)\s*=>\s*\{\s*\}\s*\}""")
_BUTTON_TAG_RE = re.compile(r"""<button\b([^>]*)>(.*?)</button>""", re.DOTALL | re.IGNORECASE)


def _collect_backend_routes(workspace: Path) -> list[tuple[str, str, str]]:
    """Devuelve lista de (archivo, método, ruta_completa_aprox) para cruzar con el frontend."""
    routes: list[tuple[str, str, str]] = []
    for py_file in _iter_source_files(workspace, (".py",)):
        rel = _rel(workspace, py_file)
        if "/tests/" in f"/{rel}":
            continue
        source = py_file.read_text(encoding="utf-8", errors="replace")
        prefix_m = re.search(r"""APIRouter\([^)]*prefix\s*=\s*["']([^"']+)["']""", source)
        prefix = prefix_m.group(1) if prefix_m else ""
        for m in re.finditer(
            r"""@(?:router|app)\.(get|post|put|patch|delete)\(\s*["']([^"']+)["']""",
            source,
        ):
            routes.append((rel, m.group(1).upper(), f"{prefix}{m.group(2)}"))
    return routes


def analyze_f10_ux_and_functional_gaps(workspace: Path) -> list[AnalyzerIssue]:
    issues: list[AnalyzerIssue] = []
    backend_routes = _collect_backend_routes(workspace)
    frontend_files = _iter_source_files(workspace, (".jsx", ".tsx"))

    # 1. Cruce Frontend <-> Backend: módulos con descarga de plantilla de importación SIN exportación real de datos
    template_routes = [
        (rel, path)
        for rel, method, path in backend_routes
        if method == "GET" and any(k in path.lower() for k in ("import-template", "template"))
    ]
    export_routes = [
        path.lower()
        for _, method, path in backend_routes
        if method == "GET" and any(k in path.lower() for k in ("export", "download-all", "export-xlsx"))
    ]

    for rel, tpl_path in template_routes:
        resource_prefix = tpl_path.lower().rsplit("/", 1)[0]  # ej. /inventory/products
        has_matching_export = any(resource_prefix in exp for exp in export_routes)
        if not has_matching_export:
            # Revisar si la plantilla genera ejemplos estáticos en código
            mod_name = _module_from_rel(rel)
            issues.append(
                AnalyzerIssue(
                    phase_number=10,
                    module=mod_name,
                    functionality_name=f"Exportación real vs plantilla ({resource_prefix})",
                    finding_kind=FindingKind.confirmed_bug,
                    severity=FindingSeverity.high,
                    title=f"Brecha UX/Funcional en '{mod_name}': solo existe descarga de plantilla de ejemplo, sin exportación real",
                    description=(
                        f"El módulo `{mod_name}` expone `{tpl_path}` (plantilla fija de importación con filas de ejemplo), "
                        f"pero no existe ningún endpoint de exportación real bajo `{resource_prefix}/export`. "
                        "Un usuario que intenta descargar su lista real solo recibirá las filas de ejemplo de la plantilla."
                    ),
                    expected_result=(
                        f"Ofrecer una acción diferenciada 'Exportar datos reales' (`GET {resource_prefix}/export`) "
                        "que consulte la base de datos y entregue todos los registros activos, separada de la plantilla vacía."
                    ),
                    actual_result=(
                        f"Solo se encontró `{tpl_path}` en `{rel}` y ningún endpoint de exportación real para `{resource_prefix}`."
                    ),
                    repro_steps=(
                        f"1. Abrir el módulo `{mod_name}` en escritorio o móvil.\n"
                        f"2. Intentar descargar el listado en Excel.\n"
                        f"3. Observar que solo se descarga la plantilla `{tpl_path}` con datos de ejemplo en lugar del inventario real."
                    ),
                    technical_log=f"Ruta detectada: GET {tpl_path} ({rel})\nRutas export existentes en el proyecto: {export_routes or 'ninguna'}",
                    probable_cause="Se implementó la descarga de plantilla para importación masiva, pero faltó implementar la exportación de registros reales.",
                    suggested_fix=(
                        f"Agregar endpoint `GET {resource_prefix}/export` consultando los registros activos en DB, "
                        "y añadir un botón claro 'Exportar Excel (datos reales)' separado de 'Descargar plantilla de ejemplo'."
                    ),
                )
            )

    # 2. Auditoría de archivos JSX/TSX (UX en escritorio y móvil)
    for ui_file in frontend_files:
        rel = _rel(workspace, ui_file)
        if any(t in rel.lower() for t in (".test.", ".spec.")):
            continue
        source = ui_file.read_text(encoding="utf-8", errors="replace")
        mod_name = _module_from_rel(rel)

        # 2a. Botón etiquetado "Descargar Excel/CSV" apuntando a una plantilla (confusión para usuarios no técnicos)
        if _DOWNLOAD_TEMPLATE_BTN_RE.search(source) and "template" in source.lower():
            m = _DOWNLOAD_TEMPLATE_BTN_RE.search(source)
            label_found = m.group(1) if m else "Descargar Excel"
            issues.append(
                AnalyzerIssue(
                    phase_number=10,
                    module=mod_name,
                    functionality_name=f"Etiqueta ambigua en {ui_file.name}",
                    finding_kind=FindingKind.recommendation,
                    severity=FindingSeverity.medium,
                    title=f"Etiqueta confusa '{label_found}' para descarga de plantilla en {rel}",
                    description=(
                        f"En `{rel}` un botón con texto '{label_found}' descarga una plantilla de ejemplo (`templatePath`), "
                        "lo que lleva a usuarios no técnicos a creer que están descargando sus datos reales."
                    ),
                    expected_result="Etiquetar claramente como 'Descargar plantilla vacía (ejemplo)' y separar la exportación real.",
                    actual_result=f"Texto '{label_found}' asociado a plantilla en {rel}.",
                    repro_steps=f"Abrir la vista que usa `{rel}` y revisar el texto del botón de descarga.",
                    technical_log=f"{rel}: etiqueta '{label_found}' vinculada a template",
                    probable_cause="Redacción genérica del botón de descarga.",
                    suggested_fix="Cambiar el texto a 'Descargar plantilla de ejemplo (.xlsx)' para evitar confusión con la exportación real.",
                )
            )

        # 2b. Botones sin acción (onClick={() => {}} o sin handler ni type="submit")
        if _DEAD_ONCLICK_RE.search(source):
            issues.append(
                AnalyzerIssue(
                    phase_number=10,
                    module=mod_name,
                    functionality_name=f"Botones interactivos en {ui_file.name}",
                    finding_kind=FindingKind.confirmed_bug,
                    severity=FindingSeverity.medium,
                    title=f"Botón con onClick vacío detectado en {rel}",
                    description=f"Se encontró `onClick={{() => {{}}}}` sin funcionalidad en `{rel}`.",
                    expected_result="Todos los botones visibles deben ejecutar una acción real o estar ocultos/deshabilitados.",
                    actual_result="Manejador `onClick` vacío.",
                    repro_steps=f"Revisar `{rel}` buscando `onClick={{() => {{}}}}`.",
                    technical_log=f"{rel}: onClick vacío detectado",
                    probable_cause="Botón de marcador de posición dejado sin implementar.",
                    suggested_fix="Conectar el botón a su acción real o retirarlo de la interfaz.",
                )
            )

        dead_btn_count = 0
        for bm in _BUTTON_TAG_RE.finditer(source):
            attrs = bm.group(1)
            if not any(
                k in attrs
                for k in ("onClick", 'type="submit"', "type='submit'", "disabled", "onMouseDown", "onPointerDown", "...")
            ):
                dead_btn_count += 1
        if dead_btn_count > 0:
            issues.append(
                AnalyzerIssue(
                    phase_number=10,
                    module=mod_name,
                    functionality_name=f"Botones sin acción en {ui_file.name}",
                    finding_kind=FindingKind.potential_risk,
                    severity=FindingSeverity.low,
                    title=f"{dead_btn_count} botón(es) sin onClick ni type='submit' en {rel}",
                    description=f"Se detectaron {dead_btn_count} etiquetas `<button>` sin `onClick` ni `type=\"submit\"` explícito en `{rel}`.",
                    expected_result="Todo botón debe tener `type=\"submit\"` dentro de un `<form>` o un evento `onClick` real.",
                    actual_result=f"{dead_btn_count} botón(es) sin handler explícito.",
                    repro_steps=f"Revisar etiquetas `<button>` en `{rel}`.",
                    technical_log=f"{rel}: {dead_btn_count} botones sin onClick/type=submit",
                    probable_cause="Botones sin tipo explícito o sin evento conectado.",
                    suggested_fix="Verificar si pertenecen a un `<form>` y declarar `type=\"submit\"` o conectar `onClick`.",
                )
            )

        # 2c. Tablas sin contenedor desplazable ni vista móvil alternativa
        if "<table" in source.lower():
            has_scroll_or_mobile = any(
                k in source for k in ("overflow-x-auto", "overflow-auto", "md:hidden", "sm:hidden", "lg:hidden")
            )
            if not has_scroll_or_mobile:
                issues.append(
                    AnalyzerIssue(
                        phase_number=10,
                        module=mod_name,
                        functionality_name=f"Adaptación móvil en {ui_file.name}",
                        finding_kind=FindingKind.potential_risk,
                        severity=FindingSeverity.medium,
                        title=f"Tabla sin scroll horizontal ni vista móvil en {rel}",
                        description=(
                            f"`{rel}` renderiza una `<table>` sin `overflow-x-auto` ni vista alternativa móvil (`md:hidden`), "
                            "lo que puede cortar columnas o romper el diseño en celulares y tabletas."
                        ),
                        expected_result="Envolver tablas en `overflow-x-auto` o proveer vista de lista/tarjetas para móvil.",
                        actual_result="Tabla sin wrapper responsive detectado.",
                        repro_steps=f"Abrir la vista `{ui_file.name}` en un viewport móvil (375px de ancho).",
                        technical_log=f"{rel}: <table> sin overflow-x-auto ni md:hidden",
                        probable_cause="Diseño pensado solo para escritorio.",
                        suggested_fix="Envolver `<table>` en `<div className=\"overflow-x-auto\">` o agregar vista móvil dedicada.",
                    )
                )

        # 2d. Uso de window.alert() nativo en lugar de feedback integrado en UI
        if _ALERT_CALL_RE.search(source):
            issues.append(
                AnalyzerIssue(
                    phase_number=10,
                    module=mod_name,
                    functionality_name=f"Mensajes de interfaz en {ui_file.name}",
                    finding_kind=FindingKind.recommendation,
                    severity=FindingSeverity.low,
                    title=f"Uso de alert() nativo del navegador en {rel}",
                    description=f"`{rel}` usa `alert()` nativo, que bloquea la pestaña y ofrece mala experiencia en móviles.",
                    expected_result="Mostrar mensajes claros integrados en la interfaz (banner o toast accesible).",
                    actual_result="Llamada a `alert(...)` detectada.",
                    repro_steps=f"Revisar llamadas `alert(` en `{rel}`.",
                    technical_log=f"{rel}: uso de alert() nativo",
                    probable_cause="Notificación rápida durante desarrollo.",
                    suggested_fix="Reemplazar `alert()` por un componente de notificación o mensaje inline en pantalla.",
                )
            )

    return issues


def run_all_static_and_ux_analyzers(workspace: Path) -> dict[int, list[AnalyzerIssue]]:
    """Ejecuta los analizadores reales de F6, F7, F8 y F10 sobre el workspace del commit auditado."""
    return {
        6: analyze_f6_resilience(workspace),
        7: analyze_f7_database(workspace),
        8: analyze_f8_app_security(workspace),
        10: analyze_f10_ux_and_functional_gaps(workspace),
    }
