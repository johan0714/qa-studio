"""Sonda de ejecución real en staging efímero (F3/F5/F8/F9) dentro del sandbox aislado.

Arranca la aplicación auditada sobre 127.0.0.1 con una base de datos efímera en /tmp,
consulta /openapi.json, ejecuta peticiones HTTP reales (salud, protección de rutas
sensibles sin token, detección de errores HTTP 500) y mide latencias reales (p50/p95/max).
"""

import json
import textwrap
from dataclasses import dataclass, field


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

    WORKSPACE = Path("/workspace")
    CANDIDATES = [
        ("backend/app/main.py", "/workspace/backend", "app.main:app"),
        ("backend/app/main.py", "/workspace", "backend.app.main:app"),
        ("app/main.py", "/workspace", "app.main:app"),
        ("main.py", "/workspace", "main:app"),
    ]

    def find_target():
        explicit = os.environ.get("QA_PROBE_APP_TARGET", "").strip()
        explicit_pypath = os.environ.get("QA_PROBE_PYTHONPATH", "").strip()
        if explicit:
            return explicit, explicit_pypath or "/workspace/backend:/workspace"
        for rel, pypath, target in CANDIDATES:
            if (WORKSPACE / rel).is_file():
                # Verificar importabilidad básica antes de elegir
                env_check = dict(os.environ)
                env_check["PYTHONPATH"] = f"{pypath}:/workspace"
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
                    return target, f"{pypath}:/workspace"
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
