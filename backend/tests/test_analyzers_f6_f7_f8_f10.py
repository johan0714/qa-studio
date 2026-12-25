from pathlib import Path

from app.modules.engine.analyzers import (
    analyze_f6_resilience,
    analyze_f7_database,
    analyze_f8_app_security,
    analyze_f10_ux_and_functional_gaps,
)


def test_f10_detects_template_without_real_export_and_avoids_false_positive(tmp_path: Path) -> None:
    router_file = tmp_path / "backend/app/modules/inventory/router.py"
    router_file.parent.mkdir(parents=True)
    router_file.write_text(
        'from fastapi import APIRouter\n'
        'router = APIRouter(prefix="/inventory")\n'
        '@router.get("/products/import-template")\n'
        'def dl(): return b""\n',
        encoding="utf-8",
    )
    modal_file = tmp_path / "frontend/src/components/ImportExcelModal.jsx"
    modal_file.parent.mkdir(parents=True)
    modal_file.write_text(
        'export default function ImportExcelModal({ templatePath }) {\n'
        '  return <a href={templatePath}>Descargar Excel</a>;\n'
        '}\n',
        encoding="utf-8",
    )

    issues = analyze_f10_ux_and_functional_gaps(tmp_path)
    assert any("sin exportación real" in i.title for i in issues)
    assert any("Etiqueta confusa" in i.title for i in issues)

    # Si agregamos el endpoint real de exportación, la brecha funcional desaparece (sin falso positivo)
    router_file.write_text(
        router_file.read_text(encoding="utf-8")
        + '\n@router.get("/products/export")\ndef export_real(): return b""\n',
        encoding="utf-8",
    )
    issues_after = analyze_f10_ux_and_functional_gaps(tmp_path)
    assert not any("sin exportación real" in i.title for i in issues_after)


def test_f10_detects_dead_button_alert_and_non_responsive_table(tmp_path: Path) -> None:
    view = tmp_path / "frontend/src/modules/sales/SalesView.jsx"
    view.parent.mkdir(parents=True)
    view.write_text(
        "export default function SalesView() {\n"
        "  const notify = () => alert('Error');\n"
        "  return <div><button onClick={() => {}}>Sin acción</button><table><tr><td>A</td></tr></table></div>;\n"
        "}\n",
        encoding="utf-8",
    )
    issues = analyze_f10_ux_and_functional_gaps(tmp_path)
    titles = [i.title for i in issues]
    assert any("onClick vacío" in t for t in titles)
    assert any("Tabla sin scroll horizontal" in t for t in titles)
    assert any("alert()" in t for t in titles)


def test_f6_f7_f8_detect_real_backend_defects(tmp_path: Path) -> None:
    svc = tmp_path / "backend/app/modules/billing/router.py"
    svc.parent.mkdir(parents=True)
    svc.write_text(
        'import os\n'
        'from fastapi import APIRouter\n'
        'from pydantic import BaseModel, Field\n'
        'SECRET_KEY = os.getenv("JWT_SECRET") or "hardcoded_dev_secret"\n'
        'router = APIRouter(prefix="/billing")\n'
        'class BadInvoice(BaseModel):\n'
        '    amount: float\n'
        'class GoodInvoice(BaseModel):\n'
        '    amount: float = Field(gt=0)\n'
        '@router.get("/admin/export")\n'
        'def export_admin(db, q):\n'
        '    db.execute(f"SELECT * FROM users WHERE name={q}")\n'
        '    try:\n'
        '        db.commit()\n'
        '    except Exception:\n'
        '        pass\n',
        encoding="utf-8",
    )

    f6 = analyze_f6_resilience(tmp_path)
    assert any("Excepción silenciada" in i.title for i in f6)
    assert any("BadInvoice.amount" in i.title for i in f6)
    assert not any("GoodInvoice.amount" in i.title for i in f6)

    f7 = analyze_f7_database(tmp_path)
    assert any("f-string" in i.title for i in f7)
    assert any("sin rollback" in i.title for i in f7)

    f8 = analyze_f8_app_security(tmp_path)
    assert any("fallback quemado" in i.title for i in f8)
    assert any("sin dependencia de autenticación" in i.title for i in f8)


def test_plain_explanation_generated_for_findings_and_safe_in_pdf() -> None:
    from app.db.models import FindingKind, FindingSeverity
    from app.modules.findings.explainer import explain_finding_plainly
    from app.modules.reports.pdf_generator import render_report_pdf

    msg = explain_finding_plainly(
        title="Brecha UX/Funcional en 'inventory': solo existe descarga de plantilla de ejemplo, sin exportación real",
        description="Solo plantilla",
        module="inventory",
        functionality_name="Exportación",
        finding_kind=FindingKind.confirmed_bug,
        severity=FindingSeverity.high,
    )
    assert "archivo de ejemplo" in msg
    assert "Prioridad alta" in msg

    pdf = render_report_pdf(
        {
            "project": {"name": "Test <ERP> & Co", "branch": "main", "commit_sha": "abc"},
            "verdict": "not_approved",
            "verdict_reason": "Prueba",
            "disclaimer": "Aviso",
            "test_matrix": {"planned": 1, "executed": 1, "passed": 0, "failed": 1, "not_run": 0},
            "findings_summary": {
                "total": 1,
                "items": [
                    {
                        "code": "QA-TST-0001",
                        "severity": "high",
                        "status": "open",
                        "title": "Botón <button> sin acción & falla",
                        "plain_explanation": msg,
                    }
                ],
            },
            "evidences_count": 0,
            "not_executed_sections_note": [],
        }
    )
    assert pdf.startswith(b"%PDF-")
