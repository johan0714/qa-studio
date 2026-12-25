"""Autodetección básica de tecnologías a partir de la estructura de un repositorio."""

from typing import Any


def detect_stack_from_files(files: list[str]) -> dict[str, Any]:
    normalized = [f.replace("\\", "/").lower() for f in files]
    basenames = {f.rsplit("/", 1)[-1] for f in normalized}
    file_set = set(normalized)

    language = ""
    framework = ""
    app_type = ""
    database_engine = ""
    install_cmd = ""
    run_cmd = ""
    test_cmd = ""
    port: int | None = None
    evidence: list[str] = []

    has_python = bool({"pyproject.toml", "requirements.txt", "setup.py", "pipfile"} & basenames)
    has_node = "package.json" in basenames

    if has_python:
        language = "Python"
        evidence.append("Archivos Python detectados (pyproject.toml / requirements.txt)")
        if "manage.py" in basenames:
            framework = "Django"
            app_type = "web"
            install_cmd = "pip install -r requirements.txt"
            run_cmd = "python manage.py runserver 0.0.0.0:8000"
            test_cmd = "python manage.py test"
            port = 8000
            evidence.append("manage.py detectado (Django)")
        elif any(f.endswith(("main.py", "app.py")) for f in file_set):
            framework = "FastAPI / Flask (confirmar)"
            app_type = "api"
            install_cmd = "pip install -e . || pip install -r requirements.txt"
            test_cmd = "pytest"
            port = 8000
            evidence.append("Entrypoint Python detectado (main.py / app.py)")

    if has_node:
        evidence.append("package.json detectado")
        if any("vite.config." in f for f in normalized):
            framework = f"{framework} + React/Vite".strip(" +")
            language = f"{language} + TypeScript/JavaScript".strip(" +") if language else "TypeScript / JavaScript"
            app_type = "fullstack" if has_python else "spa"
            if not install_cmd:
                install_cmd = "npm ci"
            if not has_python:
                if not run_cmd:
                    run_cmd = "npm run dev -- --host 0.0.0.0"
                if port is None:
                    port = 5173
            if not test_cmd:
                test_cmd = "npm test"
            evidence.append("Configuración Vite detectada")
        elif any("next.config." in f for f in normalized):
            framework = "Next.js"
            language = "TypeScript / JavaScript"
            app_type = "fullstack"
            install_cmd = "npm ci"
            run_cmd = "npm run dev"
            test_cmd = "npm test"
            port = 3000
            evidence.append("Configuración Next.js detectada")
        elif not language:
            language = "JavaScript / TypeScript"
            app_type = "web"
            install_cmd = "npm ci"
            test_cmd = "npm test"

    if any("prisma/schema.prisma" in f for f in normalized):
        database_engine = "PostgreSQL / Prisma (confirmar)"
        evidence.append("prisma/schema.prisma detectado")
    elif any("alembic.ini" in f for f in normalized):
        database_engine = "PostgreSQL / SQLAlchemy (confirmar)"
        evidence.append("alembic.ini detectado")
    elif any(f.endswith((".sqlite3", ".db")) for f in normalized):
        database_engine = "SQLite"
        evidence.append("Archivo de base de datos SQLite detectado")

    missing_fields: list[str] = []
    if not language:
        missing_fields.append("language")
    if not framework:
        missing_fields.append("framework")
    if not app_type:
        missing_fields.append("app_type")
    if not database_engine:
        missing_fields.append("database_engine")
    if not install_cmd:
        missing_fields.append("install_cmd")
    if not run_cmd:
        missing_fields.append("run_cmd")
    if not test_cmd:
        missing_fields.append("test_cmd")
    if port is None:
        missing_fields.append("port")

    return {
        "language": language,
        "framework": framework,
        "app_type": app_type,
        "database_engine": database_engine,
        "install_cmd": install_cmd,
        "run_cmd": run_cmd,
        "test_cmd": test_cmd,
        "port": port,
        "has_dockerfile": "dockerfile" in basenames,
        "has_docker_compose": any("docker-compose" in b or b == "compose.yml" for b in basenames),
        "has_github_actions": any(f.startswith(".github/workflows/") for f in normalized),
        "has_tests_dir": any("/tests/" in f or f.startswith("tests/") for f in normalized),
        "files_scanned": len(files),
        "evidence": evidence,
        "missing_fields": missing_fields,
    }
