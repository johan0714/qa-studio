"""Política estricta de comandos permitidos en el runner (sin comandos arbitrarios del usuario)."""

import re

from runner.service.policy import RunnerPolicyViolationError

_SAFE_REL_PATH_RE = re.compile(r"^[A-Za-z0-9._/\-:]+$")
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
_SAFE_FILTER_RE = re.compile(r"^[A-Za-z0-9 _\-.:]+$")
_SHELL_META_CHARS = set(";&|`$><\n\r\x00\\")


def _validate_rel_target(value: str) -> str:
    cleaned = value.strip()
    if (
        not cleaned
        or cleaned.startswith(("-", "/"))
        or _DRIVE_PREFIX_RE.match(cleaned)
        or ".." in cleaned.replace("::", "/").split("/")
    ):
        raise RunnerPolicyViolationError(f"Ruta de objetivo no permitida: {value!r}")
    if any(ch in _SHELL_META_CHARS for ch in cleaned) or not _SAFE_REL_PATH_RE.match(cleaned):
        raise RunnerPolicyViolationError(f"Caracteres no permitidos en ruta de prueba: {value!r}")
    return cleaned


def _validate_filter_expr(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or cleaned.startswith("-") or len(cleaned) > 120:
        raise RunnerPolicyViolationError(f"Expresión de filtro inválida: {value!r}")
    if any(ch in _SHELL_META_CHARS for ch in cleaned) or not _SAFE_FILTER_RE.match(cleaned):
        raise RunnerPolicyViolationError(f"Caracteres no permitidos en filtro: {value!r}")
    return cleaned


def validate_allowed_command(command: list[str]) -> list[str]:
    """Valida que un comando pertenezca estrictamente a la allowlist del runner."""
    if not command or not all(isinstance(part, str) and part for part in command):
        raise RunnerPolicyViolationError("El comando no puede estar vacío.")
    for part in command:
        if any(ch in _SHELL_META_CHARS for ch in part):
            raise RunnerPolicyViolationError("Metacaracteres de shell prohibidos en el comando.")

    head = command[0]

    # 1. Pytest: pytest [-q|-v|-s|--tb=short|--tb=no] [-k <expr>] [<rel_test_path>]
    if head == "pytest":
        normalized = ["pytest"]
        idx = 1
        while idx < len(command):
            arg = command[idx]
            if arg in {"-q", "-v", "-s", "--tb=short", "--tb=no"}:
                normalized.append(arg)
                idx += 1
            elif arg == "-k":
                if idx + 1 >= len(command):
                    raise RunnerPolicyViolationError("Falta expresión para 'pytest -k'.")
                normalized.extend(["-k", _validate_filter_expr(command[idx + 1])])
                idx += 2
            elif arg.startswith("-"):
                raise RunnerPolicyViolationError(f"Flag de pytest no permitido: {arg}")
            else:
                normalized.append(_validate_rel_target(arg))
                idx += 1
        return normalized

    # 2. Bandit: únicamente escaneo estático de solo lectura en el workspace
    if head == "bandit":
        if command == ["bandit", "-r", ".", "-q"]:
            return list(command)
        raise RunnerPolicyViolationError("Solo se permite 'bandit -r . -q' en el runner.")

    # 3. Playwright: npx [--no-install] playwright test [target] [--grep <expr>] [--reporter=list]
    if head == "npx":
        idx = 1
        normalized = ["npx"]
        if idx < len(command) and command[idx] == "--no-install":
            normalized.append("--no-install")
            idx += 1
        if command[idx : idx + 2] != ["playwright", "test"]:
            raise RunnerPolicyViolationError("Solo se permite 'npx playwright test' bajo npx.")
        normalized.extend(["playwright", "test"])
        idx += 2
        while idx < len(command):
            arg = command[idx]
            if arg == "--reporter=list":
                normalized.append(arg)
                idx += 1
            elif arg == "--grep":
                if idx + 1 >= len(command):
                    raise RunnerPolicyViolationError("Falta expresión para '--grep'.")
                normalized.extend(["--grep", _validate_filter_expr(command[idx + 1])])
                idx += 2
            elif arg.startswith("-"):
                raise RunnerPolicyViolationError(f"Flag de Playwright no permitido: {arg}")
            else:
                normalized.append(_validate_rel_target(arg))
                idx += 1
        return normalized

    raise RunnerPolicyViolationError(
        f"Comando no permitido por la política de seguridad del runner: {head!r}"
    )
