"""Generación de informes técnicos en PDF (Etapa 2)."""

from html import escape
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def render_report_pdf(summary_json: dict) -> bytes:
    """Renderiza un informe empresarial sobrio en PDF a partir de summary_json."""
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=1.8 * cm,
        rightMargin=1.8 * cm,
        topMargin=1.8 * cm,
        bottomMargin=1.8 * cm,
        title="QA Studio — Informe Técnico de Auditoría",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "QATitle",
        parent=styles["Heading1"],
        fontSize=15,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=6,
    )
    h2_style = ParagraphStyle(
        "QAH2",
        parent=styles["Heading2"],
        fontSize=11,
        textColor=colors.HexColor("#0F172A"),
        spaceBefore=12,
        spaceAfter=4,
    )
    body_style = ParagraphStyle(
        "QABody",
        parent=styles["BodyText"],
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#334155"),
    )
    disclaimer_style = ParagraphStyle(
        "QADisclaimer",
        parent=body_style,
        fontSize=8,
        textColor=colors.HexColor("#78350F"),
        backColor=colors.HexColor("#FFFBEB"),
        borderPadding=6,
    )

    project = summary_json.get("project", {})
    verdict = str(summary_json.get("verdict", "")).upper().replace("_", " ")
    verdict_reason = summary_json.get("verdict_reason", "")
    disclaimer = summary_json.get("disclaimer", "")
    matrix = summary_json.get("test_matrix", {})
    findings = summary_json.get("findings_summary", {})
    unexecuted = summary_json.get("not_executed_sections_note", [])

    elements = [
        Paragraph(f"QA Studio — Informe Técnico: {project.get('name', 'Proyecto')}", title_style),
        Paragraph(
            f"Repositorio: {project.get('repository') or 'N/A'} · "
            f"Rama: {project.get('branch', 'N/A')} · "
            f"Commit: {project.get('commit_sha') or 'N/A'}",
            body_style,
        ),
        Spacer(1, 8),
        Paragraph(f"<b>Dictamen:</b> {verdict}", body_style),
        Paragraph(f"<b>Motivo:</b> {verdict_reason}", body_style),
        Spacer(1, 6),
        Paragraph(disclaimer, disclaimer_style),
        Paragraph("1. Matriz de Pruebas", h2_style),
    ]

    matrix_table = Table(
        [
            ["Planificadas", "Ejecutadas", "Aprobadas", "Fallidas", "No ejecutadas", "Evidencias"],
            [
                str(matrix.get("planned", 0)),
                str(matrix.get("executed", 0)),
                str(matrix.get("passed", 0)),
                str(matrix.get("failed", 0)),
                str(matrix.get("not_run", 0)),
                str(summary_json.get("evidences_count", 0)),
            ],
        ],
        colWidths=[2.8 * cm] * 6,
    )
    matrix_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F1F5F9")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#334155")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("PADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    elements.append(matrix_table)

    elements.append(Paragraph(f"2. Hallazgos ({findings.get('total', 0)})", h2_style))
    items = findings.get("items", [])
    if not items:
        elements.append(Paragraph("No se registraron hallazgos en esta auditoría.", body_style))
    else:
        rows = [["Código", "Gravedad", "Estado", "Hallazgo y explicación sencilla"]]
        for item in items[:50]:
            title_txt = escape(str(item.get("title", "")))
            plain_txt = escape(str(item.get("plain_explanation", "")))
            cell_html = f"<b>{title_txt}</b>" + (f"<br/><i>{plain_txt}</i>" if plain_txt else "")
            rows.append(
                [
                    str(item.get("code", "")),
                    str(item.get("severity", "")).upper(),
                    str(item.get("status", "")),
                    Paragraph(cell_html, body_style),
                ]
            )
        findings_table = Table(rows, colWidths=[2.5 * cm, 2.2 * cm, 2.3 * cm, 10.2 * cm])
        findings_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F1F5F9")),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("PADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        elements.append(findings_table)

    elements.append(Paragraph("3. Cobertura de Fases y Secciones No Ejecutadas", h2_style))
    if unexecuted:
        elements.append(
            Paragraph(
                "Fases/secciones no ejecutadas o fuera de alcance en esta corrida: "
                + ", ".join(unexecuted),
                body_style,
            )
        )
    else:
        elements.append(Paragraph("Todas las fases configuradas fueron ejecutadas.", body_style))

    doc.build(elements)
    return buffer.getvalue()
