import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../../services/api";
import type { Project, ProjectBusinessRule, ProjectEnvVar } from "../../types/project";
import type { User } from "../../types/system";
import { ProjectsView } from "./ProjectsView";

const ADMIN: User = {
  id: "u-admin",
  email: "admin@qastudio.example",
  full_name: "Admin QA",
  role: "admin",
  is_active: true,
  created_at: "2026-12-26T00:00:00Z",
};

const SAMPLE_PROJECT: Project = {
  id: "proj-1",
  name: "Billing API",
  description: "API de facturación",
  github_installation_id: null,
  repo_owner: "acme",
  repo_name: "billing-api",
  default_branch: "main",
  target_branch: "main",
  language: "Python",
  framework: "FastAPI",
  app_type: "api",
  database_engine: "PostgreSQL",
  install_cmd: "pip install -e .",
  run_cmd: "uvicorn app.main:app",
  test_cmd: "pytest -q",
  port: 8000,
  special_instructions: "",
  detected_config: { missing_fields: ["run_cmd"] },
  is_configured: true,
  created_at: "2026-12-26T00:00:00Z",
  updated_at: "2026-12-26T00:00:00Z",
};

const SAMPLE_ENV: ProjectEnvVar = {
  id: "env-1",
  key: "STRIPE_KEY",
  is_secret: true,
  is_required: true,
  has_value: true,
  masked_preview: "••••••••",
  created_at: "2026-12-26T00:00:00Z",
};

const SAMPLE_RULE: ProjectBusinessRule = {
  id: "rule-1",
  project_id: "proj-1",
  module: "pagos",
  description: "No cobrar montos negativos",
  expected_behavior: "Responder HTTP 422",
  is_critical: true,
  confirmed_by_user: false,
  confirmed_at: null,
  created_at: "2026-12-26T00:00:00Z",
};

describe("ProjectsView", () => {
  beforeEach(() => {
    vi.spyOn(api, "listProjects").mockResolvedValue([SAMPLE_PROJECT]);
    vi.spyOn(api, "listEnvVars").mockResolvedValue([SAMPLE_ENV]);
    vi.spyOn(api, "listBusinessRules").mockResolvedValue([SAMPLE_RULE]);
  });

  it("muestra aviso cuando el usuario no ha iniciado sesión", () => {
    render(<ProjectsView user={null} />);
    expect(screen.getByText(/Inicia sesión en la sección/)).toBeInTheDocument();
  });

  it("carga proyectos, detecta stack desde GitHub, guarda configuración y elimina proyecto", async () => {
    const user = userEvent.setup();
    const detectSpy = vi.spyOn(api, "detectProject").mockResolvedValueOnce({
      project: { ...SAMPLE_PROJECT, detected_config: { missing_fields: [] } },
      commit_sha: "abcdef1234567890",
      branch: "main",
      detected: {},
      missing_fields: [],
      truncated_tree: false,
    });
    const updateSpy = vi.spyOn(api, "updateProject").mockResolvedValueOnce(SAMPLE_PROJECT);
    const deleteSpy = vi.spyOn(api, "deleteProject").mockResolvedValueOnce(undefined);

    render(<ProjectsView user={ADMIN} />);
    expect(await screen.findByText("acme/billing-api")).toBeInTheDocument();
    expect(screen.getByText(/Campos que no pudieron detectarse automáticamente/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Detectar desde GitHub" }));
    await waitFor(() => expect(detectSpy).toHaveBeenCalledWith("proj-1"));
    expect(await screen.findByText(/Detección completada en main \(abcdef1\)/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(updateSpy).toHaveBeenCalled());
    expect(await screen.findByText("Configuración actualizada.")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Eliminar" }));
    await waitFor(() => expect(deleteSpy).toHaveBeenCalledWith("proj-1"));
    expect(await screen.findByText("Proyecto eliminado.")).toBeInTheDocument();
  });

  it("resuelve ramas de GitHub y crea un proyecto nuevo", async () => {
    const user = userEvent.setup();
    vi.spyOn(api, "resolveGitHubRepo").mockResolvedValueOnce({
      owner: "acme",
      repo: "shop",
      default_branch: "main",
      is_private: false,
      description: "Tienda online",
      language: "Python",
      branches: [{ name: "main", commit_sha: "1111111aaaa" }],
    });
    const createdProj: Project = { ...SAMPLE_PROJECT, id: "proj-2", name: "Shop", repo_name: "shop" };
    const createSpy = vi.spyOn(api, "createProject").mockResolvedValueOnce(createdProj);

    render(<ProjectsView user={ADMIN} />);
    await screen.findByText("acme/billing-api");

    await user.click(screen.getByRole("button", { name: "Nuevo proyecto" }));
    await user.type(screen.getByPlaceholderText("https://github.com/org/repo"), "acme/shop");
    await user.click(screen.getByRole("button", { name: "Ramas" }));

    expect(await screen.findByText(/Repositorio verificado: acme\/shop/)).toBeInTheDocument();

    const nameInput = document.querySelector("form input[required]") as HTMLInputElement;
    await user.type(nameInput, "Shop");
    await user.click(screen.getByRole("button", { name: "Guardar proyecto" }));

    await waitFor(() => expect(createSpy).toHaveBeenCalled());
    expect(await screen.findByText('Proyecto "Shop" registrado.')).toBeInTheDocument();
  });

  it("gestiona variables cifradas y reglas de negocio (crear, confirmar y eliminar)", async () => {
    const user = userEvent.setup();
    const upsertSpy = vi.spyOn(api, "upsertEnvVar").mockResolvedValueOnce(SAMPLE_ENV);
    const delEnvSpy = vi.spyOn(api, "deleteEnvVar").mockResolvedValueOnce(undefined);
    const addRuleSpy = vi.spyOn(api, "createBusinessRule").mockResolvedValueOnce(SAMPLE_RULE);
    const updateRuleSpy = vi.spyOn(api, "updateBusinessRule").mockResolvedValueOnce({
      ...SAMPLE_RULE,
      confirmed_by_user: true,
    });
    const delRuleSpy = vi.spyOn(api, "deleteBusinessRule").mockResolvedValueOnce(undefined);

    render(<ProjectsView user={ADMIN} />);
    await screen.findByText("acme/billing-api");

    // Pestaña Variables
    await user.click(screen.getByRole("button", { name: /Variables \(1\)/ }));
    expect(await screen.findByText("STRIPE_KEY")).toBeInTheDocument();
    await user.type(screen.getByPlaceholderText("NOMBRE_VARIABLE"), "api_key");
    await user.type(screen.getByPlaceholderText("Valor (se cifra en reposo)"), "secret-123");
    await user.click(screen.getByRole("button", { name: "Guardar" }));
    await waitFor(() => expect(upsertSpy).toHaveBeenCalled());

    await user.click(screen.getByRole("button", { name: "Quitar" }));
    await waitFor(() => expect(delEnvSpy).toHaveBeenCalledWith("proj-1", "STRIPE_KEY"));

    // Pestaña Reglas
    await user.click(screen.getByRole("button", { name: /Reglas \(1\)/ }));
    expect(await screen.findByText("No cobrar montos negativos")).toBeInTheDocument();
    await user.type(screen.getByPlaceholderText("Descripción de la regla"), "Validar IVA");
    await user.type(screen.getByPlaceholderText("Comportamiento esperado"), "19% exacto");
    await user.click(screen.getByRole("button", { name: "Agregar regla" }));
    await waitFor(() => expect(addRuleSpy).toHaveBeenCalled());

    await user.click(screen.getByRole("button", { name: "Confirmar" }));
    await waitFor(() =>
      expect(updateRuleSpy).toHaveBeenCalledWith("proj-1", "rule-1", { confirmed_by_user: true })
    );

    await user.click(screen.getByRole("button", { name: "Quitar" }));
    await waitFor(() => expect(delRuleSpy).toHaveBeenCalledWith("proj-1", "rule-1"));
  });

  it("muestra mensaje de error si falla la carga inicial de proyectos", async () => {
    vi.spyOn(api, "listProjects").mockRejectedValueOnce(new Error("Error cargando repos"));
    render(<ProjectsView user={ADMIN} />);
    expect(await screen.findByText("Error cargando repos")).toBeInTheDocument();
  });
});
