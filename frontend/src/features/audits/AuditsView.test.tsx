import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../../services/api";
import type { AuditDetail } from "../../types/audit";
import type { Project } from "../../types/project";
import type { AuditProgress, AuditReport } from "../../types/report";
import type { User } from "../../types/system";
import { AuditsView } from "./AuditsView";

const USER: User = {
  id: "u-1",
  email: "qa@qastudio.example",
  full_name: "QA Lead",
  role: "auditor",
  is_active: true,
  created_at: "2026-12-26T00:00:00Z",
};

const PROJECT: Project = {
  id: "proj-1",
  name: "Billing API",
  description: "",
  github_installation_id: null,
  repo_owner: "acme",
  repo_name: "billing",
  default_branch: "main",
  target_branch: "main",
  language: "Python",
  framework: "FastAPI",
  app_type: "api",
  database_engine: "PostgreSQL",
  install_cmd: "",
  run_cmd: "",
  test_cmd: "pytest -q",
  port: 8000,
  special_instructions: "",
  detected_config: {},
  is_configured: true,
  created_at: "2026-12-26T00:00:00Z",
  updated_at: "2026-12-26T00:00:00Z",
};

const DETAIL: AuditDetail = {
  audit: {
    id: "aud-1",
    project_id: "proj-1",
    audit_type: "complete",
    branch: "main",
    commit_sha: "1234567890abcdef",
    status: "awaiting_confirmation",
    current_phase: 4,
    config_snapshot: {},
    timeout_seconds: 600,
    verdict: null,
    verdict_reason: "",
    started_at: "2026-12-26T00:00:00Z",
    finished_at: null,
    created_at: "2026-12-26T00:00:00Z",
  },
  phases: [
    { id: "ph-1", phase_number: 1, name: "Conexión", status: "completed", started_at: null, finished_at: null, summary: {} },
    { id: "ph-5", phase_number: 5, name: "Pruebas funcionales", status: "pending", started_at: null, finished_at: null, summary: {} },
  ],
  functionalities: [
    { id: "fn-1", module: "pagos", name: "Checkout", description: "", origin: "code_detected", is_critical: true, result: "not_tested" },
  ],
  test_cases: [
    {
      id: "tc-1",
      functionality_id: "fn-1",
      category: "normal",
      title: "Validar checkout",
      preconditions: "",
      inputs: {},
      expected_result: "HTTP 200",
      requires_rule_confirmation: true,
      rule_confirmed: false,
      runner_type: "pytest",
    },
  ],
  events: [
    { id: 1, phase_number: 1, level: "info", event_type: "phase.completed", message: "Commit fijado", payload: {}, created_at: "2026-12-26T00:00:01Z" },
  ],
};

const PROGRESS: AuditProgress = {
  audit_id: "aud-1",
  status: "awaiting_confirmation",
  current_phase: 4,
  branch: "main",
  commit_sha: "1234567890abcdef",
  started_at: "2026-12-26T00:00:00Z",
  finished_at: null,
  elapsed_seconds: 42,
  planned_tests: 1,
  executed_tests: 0,
  passed_tests: 0,
  failed_tests: 0,
  pending_tests: 1,
  findings_count: 0,
  critical_findings_count: 0,
  progress_percent: 0,
};

describe("AuditsView", () => {
  beforeEach(() => {
    vi.spyOn(api, "listProjects").mockResolvedValue([PROJECT]);
    vi.spyOn(api, "listAudits").mockResolvedValue([DETAIL.audit]);
    vi.spyOn(api, "getAuditDetail").mockResolvedValue(DETAIL);
    vi.spyOn(api, "getAuditProgress").mockResolvedValue(PROGRESS);
  });

  it("muestra aviso sin sesión activa", () => {
    render(<AuditsView user={null} />);
    expect(screen.getByText(/Inicia sesión en/)).toBeInTheDocument();
  });

  it("muestra progreso real, pestañas y permite confirmar reglas, ejecutar F1-F4, F5-F10, generar informe y descargar logs", async () => {
    const user = userEvent.setup();
    const planSpy = vi.spyOn(api, "runAuditPlanning").mockResolvedValueOnce(DETAIL);
    const confirmSpy = vi.spyOn(api, "confirmAuditRules").mockResolvedValueOnce({
      ...DETAIL,
      audit: { ...DETAIL.audit, status: "queued" },
    });
    const execSpy = vi.spyOn(api, "runAuditExecution").mockResolvedValueOnce({
      ...DETAIL,
      audit: { ...DETAIL.audit, status: "paused" },
    });
    const resumeSpy = vi.spyOn(api, "resumeAudit").mockResolvedValueOnce({
      ...DETAIL,
      audit: { ...DETAIL.audit, status: "queued" },
    });
    const pauseSpy = vi.spyOn(api, "pauseAudit").mockResolvedValueOnce({
      ...DETAIL,
      audit: { ...DETAIL.audit, status: "paused" },
    });
    const cancelSpy = vi.spyOn(api, "cancelAudit").mockResolvedValueOnce({
      ...DETAIL,
      audit: { ...DETAIL.audit, status: "cancelled" },
    });
    const genSpy = vi.spyOn(api, "generateReport").mockResolvedValueOnce({
      id: "rep-1",
      audit_id: "aud-1",
      verdict: "not_approved",
    } as AuditReport);
    const logsSpy = vi.spyOn(api, "downloadAuditLogs").mockResolvedValueOnce("log content");

    render(<AuditsView user={USER} />);
    expect(await screen.findByText("42s")).toBeInTheDocument();
    expect(screen.getByText("0%")).toBeInTheDocument();

    // Pestañas: Funcionalidades, Plan y Registro
    await user.click(screen.getByRole("button", { name: /Funcionalidades \(1\)/ }));
    expect(screen.getByText(/Checkout \(Crítica\)/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Plan \(1\)/ }));
    expect(screen.getByText("Validar checkout")).toBeInTheDocument();
    expect(screen.getByText("Requiere confirmación de regla de negocio")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Registro \(1\)/ }));
    expect(screen.getByText(/Commit fijado/)).toBeInTheDocument();

    // Acciones de ciclo de vida
    await user.click(screen.getByRole("button", { name: "Ejecutar F1–F4" }));
    await waitFor(() => expect(planSpy).toHaveBeenCalledWith("aud-1"));

    await user.click(screen.getByRole("button", { name: "Confirmar reglas" }));
    await waitFor(() => expect(confirmSpy).toHaveBeenCalledWith("aud-1"));

    await user.click(screen.getByRole("button", { name: "Ejecutar F5–F10" }));
    await waitFor(() => expect(execSpy).toHaveBeenCalledWith("aud-1"));

    await user.click(screen.getByRole("button", { name: "Reanudar" }));
    await waitFor(() => expect(resumeSpy).toHaveBeenCalledWith("aud-1"));

    await user.click(screen.getByRole("button", { name: "Pausar" }));
    await waitFor(() => expect(pauseSpy).toHaveBeenCalledWith("aud-1"));

    await user.click(screen.getByRole("button", { name: "Generar informe" }));
    await waitFor(() => expect(genSpy).toHaveBeenCalledWith("aud-1"));
    expect(await screen.findByText(/Informe generado \(NOT_APPROVED\)/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Logs" }));
    await waitFor(() => expect(logsSpy).toHaveBeenCalledWith("aud-1"));

    await user.click(screen.getByRole("button", { name: "Cancelar" }));
    await waitFor(() => expect(cancelSpy).toHaveBeenCalledWith("aud-1"));
  });

  it("permite crear una nueva auditoría y maneja errores de API", async () => {
    const user = userEvent.setup();
    const createSpy = vi.spyOn(api, "createAudit").mockResolvedValueOnce({
      ...DETAIL,
      audit: { ...DETAIL.audit, id: "aud-2", status: "queued" },
    });

    render(<AuditsView user={USER} />);
    await screen.findByText("42s");

    await user.click(screen.getByRole("button", { name: "Nueva auditoría" }));
    await user.click(screen.getByRole("button", { name: "Crear auditoría" }));
    await waitFor(() => expect(createSpy).toHaveBeenCalled());

    vi.spyOn(api, "runAuditPlanning").mockRejectedValueOnce(new Error("Runner gVisor no disponible"));
    await user.click(screen.getByRole("button", { name: "Ejecutar F1–F4" }));
    expect(await screen.findByText("Runner gVisor no disponible")).toBeInTheDocument();
  });

  it("explica por qué F5–F10 está deshabilitado cuando falla Fase 3 y no hay plan", async () => {
    const failedDetail: AuditDetail = {
      ...DETAIL,
      audit: { ...DETAIL.audit, status: "failed", current_phase: 3 },
      phases: [
        { id: "ph-3", phase_number: 3, name: "Preparación del entorno aislado", status: "failed", started_at: null, finished_at: null, summary: {} },
      ],
      test_cases: [],
      events: [
        {
          id: 99,
          phase_number: 3,
          level: "error",
          event_type: "phase.failed",
          message: "Fase 3 fallida (fail-closed): RUNNER_URL no configurado.",
          payload: {},
          created_at: "2026-12-26T15:55:32Z",
        },
      ],
    };
    vi.spyOn(api, "listAudits").mockResolvedValueOnce([failedDetail.audit]);
    vi.spyOn(api, "getAuditDetail").mockResolvedValueOnce(failedDetail);
    vi.spyOn(api, "getAuditProgress").mockResolvedValueOnce({
      ...PROGRESS,
      status: "failed",
      planned_tests: 0,
      pending_tests: 0,
      progress_percent: null,
    });

    render(<AuditsView user={USER} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/RUNNER_URL no configurado/);
    expect(screen.getByRole("button", { name: "Ejecutar F5–F10" })).toBeDisabled();
  });
});
