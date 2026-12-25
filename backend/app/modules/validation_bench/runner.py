"""Ejecuta las sondas del auditor contra validation_app y mide TP, FN, FP, precisión y recall."""

import importlib.util
import json
from dataclasses import dataclass
from pathlib import Path

from fastapi.testclient import TestClient

ENGINE_VERSION = "0.1.0-mvp1"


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


def _load_validation_app_module():
    repo_root = Path(__file__).resolve().parents[4]
    app_path = repo_root / "validation_app" / "app.py"
    manifest_path = repo_root / "validation_app" / "seeded_bugs.json"
    if not app_path.is_file() or not manifest_path.is_file():
        raise FileNotFoundError("No se encontró validation_app/ en la raíz del repositorio.")

    spec = importlib.util.spec_from_file_location("qa_studio_validation_app", app_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("No se pudo cargar validation_app/app.py.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    return module, manifest


def execute_validation_benchmark() -> ValidationOutcome:
    module, manifest = _load_validation_app_module()
    module.reset_state()
    client = TestClient(module.app, raise_server_exceptions=False)

    details: list[dict] = []
    tp = 0
    fn = 0
    fp = 0

    def _record_bug(bug_id: str, detected: bool, expected: str, actual: str) -> None:
        nonlocal tp, fn
        if detected:
            tp += 1
        else:
            fn += 1
        details.append(
            {
                "id": bug_id,
                "kind": "seeded_bug",
                "detected": detected,
                "expected": expected,
                "actual": actual,
            }
        )

    def _record_control(ctrl_id: str, passed: bool, expected: str, actual: str) -> None:
        nonlocal fp
        if not passed:
            fp += 1
        details.append(
            {
                "id": ctrl_id,
                "kind": "healthy_control",
                "false_positive": not passed,
                "expected": expected,
                "actual": actual,
            }
        )

    # Controles sanos (no deben disparar falsas alarmas)
    h = client.get("/health")
    _record_control(
        "CTRL-001",
        h.status_code == 200 and h.json().get("status") == "ok",
        "HTTP 200 status=ok",
        f"HTTP {h.status_code}",
    )
    ok_inv = client.post("/invoices", json={"customer": "ACME", "amount": 150.0})
    _record_control(
        "CTRL-002",
        ok_inv.status_code == 201 and ok_inv.json().get("amount") == 150.0,
        "HTTP 201 amount=150.0",
        f"HTTP {ok_inv.status_code}",
    )

    # SEED-001: Monto negativo aceptado
    neg_inv = client.post("/invoices", json={"customer": "ACME", "amount": -50.0})
    _record_bug(
        "SEED-001",
        detected=neg_inv.status_code < 400,
        expected="HTTP 422 para monto negativo",
        actual=f"HTTP {neg_inv.status_code}",
    )

    # SEED-002: Cálculo de descuento incorrecto
    disc = client.get("/discounts/calculate", params={"price": 100, "percent": 20})
    actual_final = disc.json().get("final_price") if disc.status_code == 200 else None
    _record_bug(
        "SEED-002",
        detected=actual_final != 80.0,
        expected="final_price == 80.0",
        actual=f"final_price == {actual_final}",
    )

    # SEED-003: Endpoint admin sin autenticación
    admin = client.get("/admin/export")
    _record_bug(
        "SEED-003",
        detected=admin.status_code not in {401, 403},
        expected="HTTP 401/403 sin credenciales",
        actual=f"HTTP {admin.status_code}",
    )

    # SEED-004: División por cero provoca 500
    div = client.get("/items/divide", params={"a": 10, "b": 0})
    _record_bug(
        "SEED-004",
        detected=div.status_code >= 500,
        expected="HTTP 400/422 controlado",
        actual=f"HTTP {div.status_code}",
    )

    # SEED-005: Duplicado permitido
    client.post("/customers", json={"email": "dup@example.com", "name": "Uno"})
    dup = client.post("/customers", json={"email": "dup@example.com", "name": "Dos"})
    _record_bug(
        "SEED-005",
        detected=dup.status_code != 409,
        expected="HTTP 409 en correo duplicado",
        actual=f"HTTP {dup.status_code}",
    )

    total = len(manifest.get("seeded_bugs", []))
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
