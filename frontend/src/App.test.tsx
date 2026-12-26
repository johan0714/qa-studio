import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { api, setStoredToken } from "./services/api";
import type { HealthResponse, SystemStatusResponse, User } from "./types/system";

const HEALTH_OK: HealthResponse = {
  status: "ok",
  service: "QA Studio",
  version: "0.1.0",
  database: "ok",
};

const STATUS_GVISOR_READY: SystemStatusResponse = {
  milestone: "Producción endurecida",
  environment: "production",
  sandbox: {
    configured_runtime: "gvisor",
    allow_unsandboxed_dev_runner: false,
    runner_configured: true,
    runner_reachable: true,
    runtime_detected: true,
    runtime_registered: true,
    runtime_tested: true,
    ready_for_production: true,
    ready: true,
    note: "Runtime 'runsc' verificado con ejecución real.",
  },
  github_app: { configured: false },
  ai_provider: { provider: "disabled", configured: false },
  implemented_modules: ["auth_rbac", "sandbox_policy_redaction"],
};

const ADMIN_USER: User = {
  id: "u-admin",
  email: "admin@qastudio.example",
  full_name: "Admin QA",
  role: "admin",
  is_active: true,
  created_at: "2026-12-26T00:00:00Z",
};

describe("App — Estado del sistema, autenticación y bootstrap", () => {
  beforeEach(() => {
    setStoredToken(null);
    vi.spyOn(api, "getHealth").mockResolvedValue(HEALTH_OK);
    vi.spyOn(api, "getSystemStatus").mockResolvedValue(STATUS_GVISOR_READY);
    vi.spyOn(api, "getRegistrationStatus").mockResolvedValue({
      public_registration_open: false,
      bootstrap_required: false,
      bootstrap_token_configured: false,
    });
  });

  it("muestra el diagnóstico real del sistema incluyendo verificación gVisor", async () => {
    render(<App />);

    expect(await screen.findByText("Verificado (gVisor)")).toBeInTheDocument();
    expect(screen.getByText("Operativo")).toBeInTheDocument();
    expect(screen.getByText("Conectada")).toBeInTheDocument();
    expect(screen.getByText(/detectado: sí · registrado: sí · probado: sí/)).toBeInTheDocument();
  });

  it("muestra alerta de error cuando falla la conexión con el backend", async () => {
    vi.spyOn(api, "getHealth").mockRejectedValueOnce(new Error("Backend fuera de línea"));
    render(<App />);

    expect(await screen.findByText(/Backend fuera de línea/)).toBeInTheDocument();
  });

  it("permite iniciar sesión, muestra menú de Usuarios solo para admin y cierra sesión", async () => {
    const user = userEvent.setup();
    vi.spyOn(api, "login").mockResolvedValueOnce({
      access_token: "jwt-admin-123",
      token_type: "bearer",
      user: ADMIN_USER,
    });
    vi.spyOn(api, "listUsers").mockResolvedValue([ADMIN_USER]);

    render(<App />);
    await screen.findByText("Verificado (gVisor)");

    // Sin sesión, el enlace Usuarios (adminOnly) no debe estar visible
    expect(screen.queryByRole("button", { name: "Usuarios" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Acceso y sesión" }));
    expect(screen.getByText(/El registro público está cerrado/)).toBeInTheDocument();

    const inputs = screen.getAllByRole("textbox");
    await user.type(inputs[0], "admin@qastudio.example");
    const passwordInput = document.querySelector('input[type="password"]') as HTMLInputElement;
    await user.type(passwordInput, "StrongPassword!123");
    await user.click(screen.getByRole("button", { name: "Entrar" }));

    expect(await screen.findByText("Sesión activa")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Usuarios" })).toBeInTheDocument();

    // Navegar a Usuarios y luego cerrar sesión redirige fuera de adminOnly
    await user.click(screen.getByRole("button", { name: "Usuarios" }));
    expect(await screen.findByText("Administración de usuarios")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Acceso y sesión" }));
    await user.click(screen.getByRole("button", { name: "Cerrar sesión" }));
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Usuarios" })).not.toBeInTheDocument();
    });
  });

  it("soporta bootstrap controlado con X-Bootstrap-Token cuando el sistema no está inicializado", async () => {
    const user = userEvent.setup();
    vi.spyOn(api, "getRegistrationStatus").mockResolvedValue({
      public_registration_open: false,
      bootstrap_required: true,
      bootstrap_token_configured: true,
    });
    const bootSpy = vi.spyOn(api, "bootstrapAdmin").mockResolvedValueOnce({
      access_token: "jwt-boot",
      token_type: "bearer",
      user: ADMIN_USER,
    });

    render(<App />);
    await user.click(screen.getByRole("button", { name: "Acceso y sesión" }));

    const bootTab = await screen.findByRole("button", { name: "Bootstrap administrador inicial" });
    await user.click(bootTab);

    const passwordInputs = Array.from(document.querySelectorAll('input[type="password"]')) as HTMLInputElement[];
    const textInputs = screen.getAllByRole("textbox");
    // passwordInputs[0] = X-Bootstrap-Token, passwordInputs[1] = Contraseña
    await user.type(passwordInputs[0], "super-secret-bootstrap-token-24chars");
    await user.type(textInputs[0], "Admin QA");
    await user.type(textInputs[1], "admin@qastudio.example");
    await user.type(passwordInputs[1], "StrongPassword!123");

    await user.click(screen.getByRole("button", { name: "Inicializar administrador" }));

    await waitFor(() => {
      expect(bootSpy).toHaveBeenCalledWith(
        "admin@qastudio.example",
        "Admin QA",
        "StrongPassword!123",
        "super-secret-bootstrap-token-24chars"
      );
    });
    expect(await screen.findByText("Sesión activa")).toBeInTheDocument();
  });

  it("muestra error cuando falla el inicio de sesión", async () => {
    const user = userEvent.setup();
    vi.spyOn(api, "login").mockRejectedValueOnce(new Error("Credenciales inválidas."));

    render(<App />);
    await user.click(screen.getByRole("button", { name: "Acceso y sesión" }));
    const emailInput = screen.getByRole("textbox");
    const passInput = document.querySelector('input[type="password"]') as HTMLInputElement;
    await user.type(emailInput, "bad@qastudio.example");
    await user.type(passInput, "wrong");
    await user.click(screen.getByRole("button", { name: "Entrar" }));

    expect(await screen.findByText("Credenciales inválidas.")).toBeInTheDocument();
  });

  it("muestra la matriz honesta de módulos y alcance distinguiendo estados implementados y parciales", async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByRole("button", { name: "Módulos y alcance" }));
    expect(screen.getByText("Estado de implementación")).toBeInTheDocument();
    expect(screen.getAllByText("Parcial").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("Solo API")).toBeInTheDocument();
  });
});
