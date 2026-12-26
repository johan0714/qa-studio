import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../../services/api";
import type { AuditReport, QualityGateResponse } from "../../types/report";
import type { User } from "../../types/system";
import { ReportsView } from "./ReportsView";

const USER: User = {
  id: "u-1",
  email: "qa@qastudio.example",
  full_name: "QA Lead",
  role: "auditor",
  is_active: true,
  created_at: "2026-12-26T00:00:00Z",
};

const REPORT_FAILED: AuditReport = {
  id: "rep-1",
  audit_id: "aud-1",
  verdict: "not_approved",
  not_tested_critical_count: 1,
  open_critical_count: 1,
  pdf_storage_key: null,
  generated_at: "2026-12-26T10:00:00Z",
  summary_json: {
    disclaimer: "No constituye una certificación formal.",
    project: {
      id: "proj-1",
      name: "ERP Facturación",
      repository: "acme/erp",
      branch: "main",
      commit_sha: "abc1234567890",
    },
    verdict: "not_approved",
    verdict_reason: "1 falla crítica abierta.",
    test_matrix: { planned: 10, executed: 9, passed: 8, failed: 1, not_run: 1 },
    functionalities_inventory: [],
    untested_functionalities: ["Pagos"],
    findings_summary: {
      total: 1,
      by_severity: { critical: 1 },
      by_kind: { confirmed_bug: 1 },
      items: [
        {
          code: "QA-001",
          title: "Bypass de autenticación",
          severity: "critical",
          kind: "confirmed_bug",
          status: "open",
          module: "auth",
          suggested_fix: "Validar JWT",
          plain_explanation: "Cualquier persona podría entrar sin iniciar sesión.",
        },
      ],
    },
    evidences_count: 3,
    phases_coverage: [],
    not_executed_sections_note: ["Rendimiento"],
  },
};

const REPORT_APPROVED: AuditReport = {
  ...REPORT_FAILED,
  id: "rep-2",
  audit_id: "aud-2",
  verdict: "approved",
  open_critical_count: 0,
  not_tested_critical_count: 0,
  summary_json: {
    ...REPORT_FAILED.summary_json,
    project: { ...REPORT_FAILED.summary_json.project, name: "Portal Clientes" },
    verdict: "approved",
    verdict_reason: "Todas las pruebas críticas aprobadas.",
    findings_summary: { total: 0, by_severity: {}, by_kind: {}, items: [] },
    not_executed_sections_note: [],
  },
};

const GATE_BLOCKED: QualityGateResponse = {
  audit_id: "aud-1",
  passed: false,
  gate_status: "NOT_APPROVED",
  verdict: "not_approved",
  policy_profile: "production_strict",
  policy_enforced_by: "server",
  environment: "production",
  development_intermediate_state: null,
  client_override_rejected: false,
  open_critical_count: 1,
  open_high_count: 0,
  failed_tests_count: 1,
  infra_error_tests_count: 0,
  unexecuted_tests_count: 0,
  not_tested_critical_count: 1,
  blocking_reasons: ["1 hallazgo(s) crítico(s) abierto(s)."],
  verdict_reason: "1 falla crítica abierta.",
  commit_sha: "abc1234567890",
};

const GATE_APPROVED: QualityGateResponse = {
  ...GATE_BLOCKED,
  audit_id: "aud-2",
  passed: true,
  gate_status: "APPROVED",
  verdict: "approved",
  open_critical_count: 0,
  failed_tests_count: 0,
  not_tested_critical_count: 0,
  blocking_reasons: [],
};

describe("ReportsView — Resultados y Quality Gate", () => {
  beforeEach(() => {
    vi.spyOn(api, "listReports").mockResolvedValue([REPORT_FAILED, REPORT_APPROVED]);
    vi.spyOn(api, "getQualityGate").mockImplementation(async (auditId) =>
      auditId === "aud-2" ? GATE_APPROVED : GATE_BLOCKED
    );
  });

  it("muestra aviso cuando no hay sesión", () => {
    render(<ReportsView user={null} />);
    expect(screen.getByText(/Inicia sesión en/)).toBeInTheDocument();
  });

  it("renderiza dictamen, hallazgos en lenguaje claro, Quality Gate bloqueado y cambia a informe aprobado", async () => {
    const user = userEvent.setup();
    render(<ReportsView user={USER} />);

    expect(await screen.findByText("Informe técnico — ERP Facturación")).toBeInTheDocument();
    expect(screen.getByText("Bypass de autenticación")).toBeInTheDocument();
    expect(screen.getByText(/Cualquier persona podría entrar/)).toBeInTheDocument();
    expect(await screen.findByTestId("quality-gate-panel")).toHaveTextContent(
      /NOT_APPROVED.*BLOQUEADO/
    );
    expect(screen.getByText("1 hallazgo(s) crítico(s) abierto(s).")).toBeInTheDocument();

    // Seleccionar el segundo informe (APROBADO)
    await user.click(screen.getByText("Portal Clientes"));
    expect(await screen.findByText("Informe técnico — Portal Clientes")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByTestId("quality-gate-panel")).toHaveTextContent(
        /APPROVED.*RELEASE PERMITIDO/
      );
    });
    expect(screen.getByText("No se registraron hallazgos en esta auditoría.")).toBeInTheDocument();
  });

  it("permite recalcular el informe, exportar PDF y muestra errores si fallan", async () => {
    const user = userEvent.setup();
    const regenSpy = vi.spyOn(api, "generateReport").mockResolvedValueOnce(REPORT_FAILED);
    const pdfSpy = vi
      .spyOn(api, "downloadReportPdf")
      .mockResolvedValueOnce(new Blob(["%PDF-1.4"], { type: "application/pdf" }));

    render(<ReportsView user={USER} />);
    await screen.findByText("Informe técnico — ERP Facturación");

    await user.click(screen.getByRole("button", { name: "Recalcular" }));
    await waitFor(() => expect(regenSpy).toHaveBeenCalledWith("aud-1"));

    await user.click(screen.getByRole("button", { name: /PDF \(ERP Facturación\)/ }));
    await waitFor(() => expect(pdfSpy).toHaveBeenCalledWith("aud-1"));

    vi.spyOn(api, "downloadReportPdf").mockRejectedValueOnce(new Error("Fallo generando PDF"));
    await user.click(screen.getByRole("button", { name: /PDF \(ERP Facturación\)/ }));
    expect(await screen.findByText("Fallo generando PDF")).toBeInTheDocument();
  });
});
