import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../../services/api";
import type { Finding, FindingDetail } from "../../types/finding";
import type { User } from "../../types/system";
import { FindingsView } from "./FindingsView";

const USER: User = {
  id: "u-1",
  email: "qa@qastudio.example",
  full_name: "QA",
  role: "auditor",
  is_active: true,
  created_at: "2026-12-26T00:00:00Z",
};

const FINDING: Finding = {
  id: "f-1",
  code: "QA-101",
  audit_id: "aud-1",
  project_id: "proj-1",
  test_run_id: null,
  module: "auth",
  functionality_name: "Login",
  finding_kind: "confirmed_bug",
  severity: "high",
  status: "open",
  title: "Falta validación de contraseña",
  description: "Acepta contraseñas vacías",
  expected_result: "HTTP 422",
  actual_result: "HTTP 200",
  repro_steps: "1. Enviar password vacío",
  technical_log_redacted: "POST /login -> 200",
  probable_cause: "Validación faltante",
  suggested_fix: "Exigir min_length=10",
  plain_explanation: "El sistema permite entrar sin contraseña.",
  fingerprint: "fp-1",
  created_at: "2026-12-26T00:00:00Z",
  updated_at: "2026-12-26T00:00:00Z",
};

const DETAIL: FindingDetail = {
  finding: FINDING,
  evidences: [
    {
      id: "ev-1",
      audit_id: "aud-1",
      test_run_id: null,
      finding_id: "f-1",
      evidence_type: "log",
      storage_key: "aud-1/ev.log",
      mime_type: "text/plain",
      size_bytes: 128,
      sha256_hash: "abcdef0123456789abcdef",
      is_redacted: true,
      created_at: "2026-12-26T00:00:00Z",
    },
  ],
};

describe("FindingsView", () => {
  beforeEach(() => {
    vi.spyOn(api, "listProjects").mockResolvedValue([]);
    vi.spyOn(api, "listAudits").mockResolvedValue([]);
    vi.spyOn(api, "listFindings").mockResolvedValue([FINDING]);
    vi.spyOn(api, "getFindingDetail").mockResolvedValue(DETAIL);
  });

  it("muestra aviso sin sesión", () => {
    render(<FindingsView user={null} />);
    expect(screen.getByText(/Inicia sesión en/)).toBeInTheDocument();
  });

  it("lista hallazgos, muestra detalle con evidencia SHA256 y actualiza estado", async () => {
    const user = userEvent.setup();
    const updateSpy = vi
      .spyOn(api, "updateFindingStatus")
      .mockResolvedValueOnce({ ...FINDING, status: "verified" });

    render(<FindingsView user={USER} />);
    expect(await screen.findByText("QA-101")).toBeInTheDocument();
    expect(await screen.findByText(/SHA256: abcdef012345/)).toBeInTheDocument();
    expect(screen.getByText("El sistema permite entrar sin contraseña.")).toBeInTheDocument();

    const selects = screen.getAllByRole("combobox");
    await user.selectOptions(selects[selects.length - 1], "verified");
    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith("f-1", "verified"));
  });

  it("muestra error cuando falla la carga de hallazgos", async () => {
    vi.spyOn(api, "listFindings").mockRejectedValueOnce(new Error("Fallo listando hallazgos"));
    render(<FindingsView user={USER} />);
    expect(await screen.findByText("Fallo listando hallazgos")).toBeInTheDocument();
  });
});
