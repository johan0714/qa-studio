"""Sonda de ejecución real en staging efímero (F3/F5/F8/F9) dentro del sandbox aislado.

Arranca la aplicación auditada sobre 127.0.0.1 con una base de datos efímera en /tmp,
consulta /openapi.json, ejecuta peticiones HTTP reales (salud, protección de rutas
sensibles sin token, detección de errores HTTP 500) y mide latencias reales (p50/p95/max).
"""

import json
import os
import subprocess
import sys
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

from app.db.models import FindingKind, FindingSeverity
from app.modules.engine.analyzers import AnalyzerIssue


@dataclass(frozen=True)
class LiveProbeResult:
    booted: bool
    app_target: str = ""
    boot_error: str = ""
    requests_count: int = 0
    ok_count: int = 0
    server_errors: list[dict] = field(default_factory=list)
    unauthenticated_exposures: list[dict] = field(default_factory=list)
    p50_ms: float | None = None
    p95_ms: float | None = None
    max_ms: float | None = None
    raw_endpoints: list[dict] = field(default_factory=list)


# Script Python autocontenido que corre DENTRO del contenedor gVisor (--network none, uid 65532)
# usando únicamente stdlib + httpx + uvicorn (ya instalados en qa-studio-runner:base).
SANDBOX_LIVE_PROBE_SCRIPT = textwrap.dedent(
    r"""
    import importlib
    import json
    import os
    import socket
    import subprocess
    import sys
    import time
    from pathlib import Path

    import httpx

    WORKSPACE = Path(os.environ.get("QA_PROBE_WORKSPACE", "/workspace"))
    CANDIDATES = [
        ("backend/app/main.py", str(WORKSPACE / "backend"), "app.main:app"),
        ("backend/app/main.py", str(WORKSPACE), "backend.app.main:app"),
        ("app/main.py", str(WORKSPACE), "app.main:app"),
        ("main.py", str(WORKSPACE), "main:app"),
        ("app.py", str(WORKSPACE), "app:app"),
    ]

    def find_target():
        explicit = os.environ.get("QA_PROBE_APP_TARGET", "").strip()
        explicit_pypath = os.environ.get("QA_PROBE_PYTHONPATH", "").strip()
        if explicit:
            return explicit, explicit_pypath or f"{WORKSPACE / 'backend'}{os.pathsep}{WORKSPACE}"
        for rel, pypath, target in CANDIDATES:
            if (WORKSPACE / rel).is_file():
                # Verificar importabilidad básica antes de elegir
                env_check = dict(os.environ)
                env_check["PYTHONPATH"] = f"{pypath}{os.pathsep}{WORKSPACE}"
                env_check.setdefault("DATABASE_URL", "sqlite:////tmp/qa_staging.db")
                mod_name = target.split(":")[0]
                p = subprocess.run(
                    [sys.executable, "-c", f"import importlib; importlib.import_module({mod_name!r})"],
                    env=env_check,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if p.returncode == 0:
                    return target, f"{pypath}{os.pathsep}{WORKSPACE}"
        return "", ""

    def pick_free_port():
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def percentile(values, pct):
        if not values:
            return None
        ordered = sorted(values)
        idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
        return round(ordered[idx], 2)

    target, pypath = find_target()
    if not target:
        print(json.dumps({
            "booted": False,
            "app_target": "",
            "boot_error": "No se encontró un entrypoint ASGI (FastAPI) importable con las dependencias del sandbox."
        }))
        sys.exit(0)

    port = pick_free_port()
    env = dict(os.environ)
    env["PYTHONPATH"] = pypath
    env.setdefault("DATABASE_URL", "sqlite:////tmp/qa_staging.db")
    env.setdefault("ENVIRONMENT", "development")
    env.setdefault("SECRET_KEY", "qa-studio-ephemeral-staging-secret-key-32chars")
    env.setdefault("JWT_SECRET", "qa-studio-ephemeral-staging-jwt-secret-32chars")

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", target, "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(WORKSPACE),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    base_url = f"http://127.0.0.1:{port}"
    booted = False
    try:
        with httpx.Client(timeout=5.0) as client:
            for _ in range(30):
                if proc.poll() is not None:
                    break
                try:
                    r = client.get(f"{base_url}/openapi.json")
                    if r.status_code < 500:
                        booted = True
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.25)

            if not booted:
                proc.terminate()
                try:
                    out, err = proc.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    out, err = proc.communicate()
                print(json.dumps({
                    "booted": False,
                    "app_target": target,
                    "boot_error": (err or out or "La aplicación no respondió dentro del tiempo de espera.")[:1200]
                }))
                sys.exit(0)

            paths_to_probe = []
            try:
                oa = client.get(f"{base_url}/openapi.json")
                if oa.status_code == 200:
                    schema = oa.json()
                    for path, methods in schema.get("paths", {}).items():
                        if "{" in path:
                            continue
                        if "get" in methods:
                            paths_to_probe.append(path)
            except Exception:
                pass

            if not paths_to_probe:
                paths_to_probe = ["/health", "/api/v1/health", "/"]

            latencies = []
            server_errors = []
            unauth_exposures = []
            raw_endpoints = []
            ok_count = 0

            SENSITIVE_KEYWORDS = ("admin", "export", "config", "settings", "users", "backup", "secret")

            for path in paths_to_probe[:25]:
                t0 = time.perf_counter()
                try:
                    resp = client.get(f"{base_url}{path}")
                    dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    latencies.append(dt_ms)
                    entry = {"method": "GET", "path": path, "status_code": resp.status_code, "latency_ms": dt_ms}
                    raw_endpoints.append(entry)
                    if resp.status_code >= 500:
                        server_errors.append({**entry, "body_preview": resp.text[:300]})
                    else:
                        ok_count += 1
                    low = path.lower()
                    if resp.status_code == 200 and any(k in low for k in SENSITIVE_KEYWORDS):
                        unauth_exposures.append(entry)
                except httpx.HTTPError as exc:
                    server_errors.append({"method": "GET", "path": path, "status_code": 0, "body_preview": str(exc)[:300]})

            print(json.dumps({
                "booted": True,
                "app_target": target,
                "boot_error": "",
                "requests_count": len(raw_endpoints),
                "ok_count": ok_count,
                "server_errors": server_errors,
                "unauthenticated_exposures": unauth_exposures,
                "p50_ms": percentile(latencies, 50),
                "p95_ms": percentile(latencies, 95),
                "max_ms": round(max(latencies), 2) if latencies else None,
                "raw_endpoints": raw_endpoints,
            }))
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
    """
).strip()


def parse_live_probe_output(stdout: str, fallback_stderr: str = "") -> LiveProbeResult:
    """Parsea la salida JSON de SANDBOX_LIVE_PROBE_SCRIPT de forma segura."""
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    for line in reversed(lines):
        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)
                return LiveProbeResult(
                    booted=bool(data.get("booted", False)),
                    app_target=str(data.get("app_target", "")),
                    boot_error=str(data.get("boot_error", "")),
                    requests_count=int(data.get("requests_count", 0)),
                    ok_count=int(data.get("ok_count", 0)),
                    server_errors=list(data.get("server_errors", [])),
                    unauthenticated_exposures=list(data.get("unauthenticated_exposures", [])),
                    p50_ms=data.get("p50_ms"),
                    p95_ms=data.get("p95_ms"),
                    max_ms=data.get("max_ms"),
                    raw_endpoints=list(data.get("raw_endpoints", [])),
                )
            except (json.JSONDecodeError, TypeError, ValueError):
                continue
    return LiveProbeResult(
        booted=False,
        boot_error=(fallback_stderr or stdout or "Salida no JSON del prober en sandbox.")[:600],
    )


def probe_result_to_issues(probe: LiveProbeResult) -> list[AnalyzerIssue]:
    """Convierte los resultados reales del prober HTTP en hallazgos estructurados del motor."""
    if not probe.booted:
        return []
    live_issues: list[AnalyzerIssue] = []
    for err_item in probe.server_errors:
        live_issues.append(
            AnalyzerIssue(
                phase_number=5,
                module="integracion_http",
                functionality_name=f"{err_item.get('method', 'GET')} {err_item.get('path', '')}",
                finding_kind=FindingKind.confirmed_bug,
                severity=FindingSeverity.critical,
                title=f"Error HTTP {err_item.get('status_code')} en vivo al consultar {err_item.get('path')}",
                description="Al ejecutar la aplicación en staging aislado y consultar el endpoint, el servidor respondió con un error interno.",
                expected_result="Respuesta controlada (< HTTP 500).",
                actual_result=f"HTTP {err_item.get('status_code')}: {err_item.get('body_preview', '')}",
                repro_steps=f"1. Arrancar {probe.app_target}\n2. Enviar GET {err_item.get('path')}",
                technical_log=str(err_item),
                probable_cause="Excepción no controlada o dependencia faltante en el endpoint.",
                suggested_fix="Revisar el traceback del endpoint y devolver un error controlado o corregir la consulta.",
            )
        )
    for exp_item in probe.unauthenticated_exposures:
        live_issues.append(
            AnalyzerIssue(
                phase_number=8,
                module="seguridad_runtime",
                functionality_name=f"GET {exp_item.get('path', '')}",
                finding_kind=FindingKind.confirmed_bug,
                severity=FindingSeverity.critical,
                title=f"Endpoint sensible accesible SIN autenticación en vivo: GET {exp_item.get('path')}",
                description=(
                    f"Al consultar `{exp_item.get('path')}` sin cabecera Authorization sobre la aplicación "
                    "ejecutándose en staging aislado, el servidor devolvió HTTP 200."
                ),
                expected_result="Rechazar la solicitud sin token con HTTP 401 o 403.",
                actual_result=f"HTTP 200 sin credenciales ({exp_item.get('latency_ms')} ms).",
                repro_steps=f"1. Arrancar {probe.app_target}\n2. Ejecutar GET {exp_item.get('path')} sin Authorization.",
                technical_log=str(exp_item),
                probable_cause="Ruta sensible sin protección efectiva de autenticación en tiempo de ejecución.",
                suggested_fix="Exigir autenticación (Depends(get_current_user) / require_admin) en esta ruta.",
            )
        )
    return live_issues


def run_live_probe_on_directory(
    workspace_dir: Path,
    timeout_seconds: int = 30,
) -> LiveProbeResult:
    """Ejecuta el prober HTTP real del motor sobre un directorio de aplicación local de primera parte."""
    env = dict(os.environ)
    env["QA_PROBE_WORKSPACE"] = str(workspace_dir.resolve())
    try:
        proc = subprocess.run(
            [sys.executable, "-c", SANDBOX_LIVE_PROBE_SCRIPT],
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return LiveProbeResult(booted=False, boot_error=str(exc)[:600])
    return parse_live_probe_output(proc.stdout, proc.stderr)
