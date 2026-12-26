import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { api } from "../../services/api";
import type { User } from "../../types/system";
import { ValidationView, type ValidationRunItem } from "./ValidationView";

const USER: User = {
  id: "u-1",
  email: "qa@qastudio.example",
  full_name: "QA",
  role: "auditor",
  is_active: true,
  created_at: "2026-12-26T00:00:00Z",
};

const RUN: ValidationRunItem = {
  id: "val-1",
  engine_version: "0.2.0",
  seed_app_version: "1.0.0",
  seeded_bugs_total: 5,
  detected_true_positives: 2,
  missed_false_negatives: 3,
  false_positives: 0,
  metrics_json: {
    precision: 1.0,
    recall: 0.4,
    details: [
      { id: "SEED-001", kind: "bug", detected: true, expected: "detect", actual: "detected" },
    ],
  },
  executed_at: "2026-12-26T10:00:00Z",
};

describe("ValidationView", () => {
  it("muestra aviso sin sesión", () => {
    render(<ValidationView user={null} />);
    expect(screen.getByText(/Inicia sesión en/)).toBeInTheDocument();
  });

  it("carga historial y ejecuta una medición nueva de validation_app", async () => {
    const user = userEvent.setup();
    vi.spyOn(api, "listValidationRuns").mockResolvedValueOnce([]);
    const runSpy = vi.spyOn(api, "runValidationBench").mockResolvedValueOnce(RUN);

    render(<ValidationView user={USER} />);
    expect(await screen.findByText("Sin mediciones registradas todavía.")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Ejecutar validación" }));
    await waitFor(() => expect(runSpy).toHaveBeenCalled());
    expect(await screen.findByText("SEED-001")).toBeInTheDocument();
    expect(screen.getByText("2/5")).toBeInTheDocument();
  });

  it("muestra error cuando falla la ejecución de validación", async () => {
    const user = userEvent.setup();
    vi.spyOn(api, "listValidationRuns").mockResolvedValueOnce([]);
    vi.spyOn(api, "runValidationBench").mockRejectedValueOnce(new Error("Fallo benchmark"));

    render(<ValidationView user={USER} />);
    await screen.findByText("Sin mediciones registradas todavía.");
    await user.click(screen.getByRole("button", { name: "Ejecutar validación" }));
    expect(await screen.findByText("Fallo benchmark")).toBeInTheDocument();
  });
});
