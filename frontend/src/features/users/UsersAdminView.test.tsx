import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { api } from "../../services/api";
import type { User } from "../../types/system";
import { UsersAdminView } from "./UsersAdminView";

const ADMIN: User = {
  id: "u-1",
  email: "admin@qastudio.example",
  full_name: "Admin Principal",
  role: "admin",
  is_active: true,
  created_at: "2026-12-26T00:00:00Z",
};

const AUDITOR: User = {
  id: "u-2",
  email: "auditor@qastudio.example",
  full_name: "Ana Torres",
  role: "auditor",
  is_active: true,
  created_at: "2026-12-26T01:00:00Z",
};

describe("UsersAdminView", () => {
  it("bloquea acceso a usuarios no administradores o sin sesión", () => {
    const { rerender } = render(<UsersAdminView user={null} />);
    expect(screen.getByText(/restringida exclusivamente/)).toBeInTheDocument();

    rerender(<UsersAdminView user={AUDITOR} />);
    expect(screen.getByText(/restringida exclusivamente/)).toBeInTheDocument();
  });

  it("lista usuarios y permite al administrador crear una cuenta nueva", async () => {
    const user = userEvent.setup();
    vi.spyOn(api, "listUsers").mockResolvedValueOnce([ADMIN]);
    const createSpy = vi.spyOn(api, "createUser").mockResolvedValueOnce(AUDITOR);

    render(<UsersAdminView user={ADMIN} />);
    expect(await screen.findByText("Admin Principal")).toBeInTheDocument();
    expect(screen.getByText("Usuarios registrados (1)")).toBeInTheDocument();

    await user.type(screen.getByPlaceholderText("Ej. Ana Torres"), "Ana Torres");
    await user.type(screen.getByPlaceholderText("ana@empresa.com"), "auditor@qastudio.example");
    const pwd = document.querySelector('input[type="password"]') as HTMLInputElement;
    await user.type(pwd, "TemporalPass!123");
    await user.click(screen.getByRole("button", { name: "Crear usuario" }));

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledWith({
        email: "auditor@qastudio.example",
        full_name: "Ana Torres",
        password: "TemporalPass!123",
        role: "auditor",
      });
    });
    expect(await screen.findByText(/Cuenta creada para auditor@qastudio.example/)).toBeInTheDocument();
    expect(screen.getByText("Usuarios registrados (2)")).toBeInTheDocument();
  });

  it("muestra error cuando falla la carga o creación de usuarios", async () => {
    const user = userEvent.setup();
    vi.spyOn(api, "listUsers").mockRejectedValueOnce(new Error("Fallo listando usuarios"));

    render(<UsersAdminView user={ADMIN} />);
    expect(await screen.findByText("Fallo listando usuarios")).toBeInTheDocument();

    vi.spyOn(api, "createUser").mockRejectedValueOnce(new Error("Correo ya registrado"));
    await user.type(screen.getByPlaceholderText("Ej. Ana Torres"), "Dup");
    await user.type(screen.getByPlaceholderText("ana@empresa.com"), "dup@qastudio.example");
    const pwd = document.querySelector('input[type="password"]') as HTMLInputElement;
    await user.type(pwd, "TemporalPass!123");
    await user.click(screen.getByRole("button", { name: "Crear usuario" }));

    expect(await screen.findByText("Correo ya registrado")).toBeInTheDocument();
  });
});
