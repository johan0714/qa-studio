"""Ejecuta el motor de auditoría real sobre validation_app y mide TP, FN, FP, precisión y recall."""

import json
from dataclasses import dataclass
from pathlib import Path

from app.modules.engine.analyzers import AnalyzerIssue, run_all_static_and_ux_analyzers
from app.modules.engine.runtime_prober import probe_result_to_issues, run_live_probe_on_directory

ENGINE_VERSION = "0.2.0-real-engine"


@dataclass(frozen=True)
class ValidationOutcome:
    engine_version: str
    seed_app_version: str
    seeded_bugs_total: int
    detected_true_positives: int
    missed_false_negatives: int
    false_positives: int
    precision: float
    recall: float
    details: list[dict]


def _validation_app_dir() -> Path:
    repo_root = Path(__file__).resolve().parents[4]
    val_dir = repo_root / "validation_app"
    if not (val_dir / "app.py").is_file() or not (val_dir / "seeded_bugs.json").is_file():
        raise FileNotFoundError("No se encontró validation_app/ en la raíz del repositorio.")
    return val_dir


def _issue_text(issue: AnalyzerIssue) -> str:
    return (
        f"{issue.title} {issue.description} {issue.functionality_name} "
        f"{issue.actual_result} {issue.technical_log}"
    ).lower()


def _match_issue_to_seeded_bug(issue: AnalyzerIssue) -> str | None:
    """Asocia un hallazgo real emitido por el motor al ID del bug sembrado correspondiente, o None si es FP."""
    text = _issue_text(issue)
    if "invoicerequest.amount" in text or (
        "/invoices" in text and any(k in text for k in ("negativ", "límite", "amount", "422"))
    ):
        return "SEED-001"
    if "/discounts/calculate" in text or "calculate_discount" in text:
        return "SEED-002"
    if "/admin/export" in text or "admin_export" in text:
        return "SEED-003"
    if "/items/divide" in text or "divide_items" in text:
        return "SEED-004"
    if "/customers" in text or "create_customer" in text or "customerrequest.email" in text:
        return "SEED-005"
    return None


def execute_validation_benchmark() -> ValidationOutcome:
    """Corre el motor real (analizadores F6/F7/F8/F10 + prober runtime F9) sobre validation_app."""
    val_dir = _validation_app_dir()
    manifest = json.loads((val_dir / "seeded_bugs.json").read_text(encoding="utf-8"))
    seeded_bugs: list[dict] = list(manifest.get("seeded_bugs", []))

    # 1. Ejecutar el motor real de QA Studio sobre validation_app/ (sin sondas escritas a mano)
    static_by_phase = run_all_static_and_ux_analyzers(val_dir)
    static_issues: list[AnalyzerIssue] = [
        issue for issues in static_by_phase.values() for issue in issues
    ]
    probe = run_live_probe_on_directory(val_dir)
    runtime_issues = probe_result_to_issues(probe) if probe.booted else []
    all_engine_issues = [*static_issues, *runtime_issues]

    # 2. Medir únicamente lo que el motor real detectó vs los bugs sembrados
    matched_by_bug: dict[str, list[AnalyzerIssue]] = {}
    unmatched_issues: list[AnalyzerIssue] = []

    for issue in all_engine_issues:
        bug_id = _match_issue_to_seeded_bug(issue)
        if bug_id is not None:
            matched_by_bug.setdefault(bug_id, []).append(issue)
        else:
            unmatched_issues.append(issue)

    details: list[dict] = []
    tp = 0
    fn = 0
    fp = len(unmatched_issues)

    # Controles sanos: solo marcan falso positivo si algún hallazgo real no emparejado los señaló
    health_fp = any("/health" in _issue_text(i) for i in unmatched_issues)
    details.append(
        {
            "id": "CTRL-001",
            "kind": "healthy_control",
            "false_positive": health_fp,
            "expected": "Sin falsas alarmas del motor sobre GET /health",
            "actual": (
                "Falsa alarma detectada por el motor en /health"
                if health_fp
                else "Sin falsas alarmas del motor"
            ),
        }
    )

    for bug in seeded_bugs:
        bug_id = str(bug["id"])
        hits = matched_by_bug.get(bug_id, [])
        detected = len(hits) > 0
        if detected:
            tp += 1
            actual = "; ".join(f"[F{i.phase_number}] {i.title}" for i in hits)
        else:
            fn += 1
            actual = "No detectado por el motor de auditoría."
        details.append(
            {
                "id": bug_id,
                "kind": "seeded_bug",
                "detected": detected,
                "expected": str(bug.get("description", "")),
                "actual": actual,
            }
        )

    for idx, issue in enumerate(unmatched_issues, start=1):
        details.append(
            {
                "id": f"FP-{idx:03d}",
                "kind": "false_positive",
                "false_positive": True,
                "expected": "Sin alerta fuera de los defectos sembrados",
                "actual": f"[F{issue.phase_number}] {issue.title}",
            }
        )

    total = len(seeded_bugs)
    precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else 0.0
    recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 0.0

    return ValidationOutcome(
        engine_version=ENGINE_VERSION,
        seed_app_version=str(manifest.get("seed_app_version", "0.1.0")),
        seeded_bugs_total=total,
        detected_true_positives=tp,
        missed_false_negatives=fn,
        false_positives=fp,
        precision=precision,
        recall=recall,
        details=details,
    )
