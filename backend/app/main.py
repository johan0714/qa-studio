from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.db.session import engine
from app.modules.ai.router import router as ai_router
from app.modules.audits.router import router as audits_router
from app.modules.auth.router import router as auth_router
from app.modules.evidences.router import router as evidences_router
from app.modules.findings.router import router as findings_router
from app.modules.github.router import router as github_router
from app.modules.history.router import router as history_router
from app.modules.projects.router import router as projects_router
from app.modules.reports.router import router as reports_router
from app.modules.sandbox.manager import inspect_host_sandbox_capability
from app.modules.sandbox.router import router as sandbox_router
from app.modules.validation_bench.router import router as validation_bench_router

settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="Plano de control modular para QA Studio.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router, prefix="/api/v1")
app.include_router(github_router, prefix="/api/v1")
app.include_router(projects_router, prefix="/api/v1")
app.include_router(sandbox_router, prefix="/api/v1")
app.include_router(audits_router, prefix="/api/v1")
app.include_router(findings_router, prefix="/api/v1")
app.include_router(evidences_router, prefix="/api/v1")
app.include_router(reports_router, prefix="/api/v1")
app.include_router(history_router, prefix="/api/v1")
app.include_router(ai_router, prefix="/api/v1")
app.include_router(validation_bench_router, prefix="/api/v1")


@app.get("/api/v1/health", tags=["system"])
def health_check() -> dict:
    db_status = "ok"
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError:
        db_status = "error"

    return {
        "status": "ok" if db_status == "ok" else "degraded",
        "service": settings.app_name,
        "version": "0.1.0",
        "database": db_status,
    }


@app.get("/api/v1/system/status", tags=["system"])
def system_status() -> dict:
    sandbox_cap = inspect_host_sandbox_capability()
    return {
        "milestone": "Fase posterior — Pausa/Reanudar, NodeWebAdapter, Celery y Gobierno IA",
        "environment": settings.environment,
        "sandbox": {
            "configured_runtime": sandbox_cap["configured_runtime"],
            "allow_unsandboxed_dev_runner": sandbox_cap["allow_unsandboxed_dev_runner"],
            "runner_configured": sandbox_cap.get("runner_configured", False),
            "runner_reachable": sandbox_cap.get("runner_reachable", False),
            "runtime_detected": sandbox_cap.get("runtime_detected", False),
            "runtime_registered": sandbox_cap.get("runtime_registered", False),
            "runtime_tested": sandbox_cap.get("runtime_tested", False),
            "ready_for_production": sandbox_cap.get("ready_for_production", False),
            "ready": sandbox_cap["ready"],
            "note": sandbox_cap["reason"],
        },
        "github_app": {
            "configured": bool(settings.github_app_id and settings.github_app_private_key_path),
        },
        "ai_provider": {
            "provider": settings.ai_provider,
            "configured": settings.ai_provider != "disabled" and bool(settings.ai_api_key),
        },
        "implemented_modules": [
            "core_config",
            "db_schema_v1",
            "auth_rbac",
            "platform_audit_log",
            "github_readonly",
            "projects_crud_env_rules_detect",
            "sandbox_policy_redaction",
            "engine_f1_f4_planning",
            "engine_adapters_python_node",
            "audits_lifecycle_pause_resume",
            "evidences_sha256_redacted",
            "findings_management",
            "engine_f5_f8_execution",
            "realtime_progress_sse_logs",
            "reports_deterministic_verdict",
            "reports_pdf_export",
            "history_and_comparison",
            "ai_provider_sanitizer_consent",
            "celery_worker_tasks",
            "validation_bench_seeded_bugs",
        ],
    }
