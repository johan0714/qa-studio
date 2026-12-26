import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../../services/api";
import type { Project } from "../../types/project";
import type { User } from "../../types/system";
import { HistoryView } from "./HistoryView";

const USER: User = {
  id: "u-1",
  email: "qa@qastudio.example",
  full_name: "QA",
  role: "auditor",
  is_active: true,
  created_at: "2026-12-26T00:00:00Z",
};

const PROJECT: Project = {
  id: "proj-1",
  name: "Shop API",
  description: "",
  github_installation_id: null,
  repo_owner: "acme",
  repo_name: "shop",
  default_branch: "main",
  target_branch: "main",
  language: "Python",
  framework: "FastAPI",
  app_type: "api",
  database_engine: "PostgreSQL",
  install_cmd: "",
  run_cmd: "",
  test_cmd: "",
  port: null,
  special_instructions: "",
  detected_config: {},
  is_configured: true,
  created_at: "2026-12-26T00:00:00Z",
  updated_at: "2026-12-26T00:00:00Z",
};

describe("HistoryView", () => {
  beforeEach(() => {
    vi.spyOn(api, "listProjects").mockResolvedValue([PROJECT]);
    vi.spyOn(api, "getProjectHistory").mockResolvedValue([
      {
        audit_id: "aud-new-001",
        audit_type: "regression",
        branch: "main",
        commit_sha: "bbbbbbb111",
        status: "completed",
        verdict: "approved",
        executed_tests: 10,
        passed_tests: 10,
        failed_tests: 0,
        findings_total: 0,
        critical_findings: 0,
        created_at: "2026-12-26T02:00:00Z",
        finished_at: "2026-12-26T02:05:00Z",
      },
      {
        audit_id: "aud-old-001",
        audit_type: "complete",
        branch: "main",
        commit_sha: "aaaaaaa111",
        status: "completed",
        verdict: "not_approved",
        executed_tests: 10,
        passed_tests: 9,
        failed_tests: 1,
        findings_total: 1,
        critical_findings: 1,
        created_at: "2026-12-25T02:00:00Z",
        finished_at: "2026-12-25T02:05:00Z",
      },
    ]);
  });

  it("bloquea vista si no hay sesión", () => {
    render(<HistoryView user={null} />);
    expect(screen.getByText(/Inicia sesión en/)).toBeInTheDocument();
  });

  it("muestra historial y compara regresión entre dos auditorías", async () => {
    const user = userEvent.setup();
    const compareSpy = vi.spyOn(api, "compareAudits").mockResolvedValueOnce({
      project_id: "proj-1",
      base_audit: { id: "aud-old-001", branch: "main", commit_sha: "aaaaaaa", verdict: "not_approved" },
      target_audit: { id: "aud-new-001", branch: "main", commit_sha: "bbbbbbb", verdict: "approved" },
      fixed_findings: [{ code: "QA-1", title: "Bug corregido", severity: "critical", module: "auth" }],
      new_findings: [],
      recurring_findings: [],
      improved_functionalities: [],
      regressed_functionalities: [],
      delta_summary: {
        fixed_count: 1,
        new_count: 0,
        recurring_count: 0,
        findings_delta: -1,
        improved_functionalities_count: 1,
        regressed_functionalities_count: 0,
      },
    });

    render(<HistoryView user={USER} />);
    expect(await screen.findByText(/main · bbbbbbb/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Comparar" }));
    await waitFor(() => expect(compareSpy).toHaveBeenCalledWith("aud-old-001", "aud-new-001"));
    expect(await screen.findByText("Corregidos (1)")).toBeInTheDocument();
    expect(screen.getByText(/Bug corregido/)).toBeInTheDocument();
  });
});
