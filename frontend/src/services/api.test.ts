import { afterEach, describe, expect, it, vi } from "vitest";
import { api, getStoredToken, setStoredToken } from "./api";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("services/api", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    setStoredToken(null);
  });

  it("gestiona el token en localStorage e inyecta Authorization Bearer", async () => {
    expect(getStoredToken()).toBeNull();
    setStoredToken("jwt-demo-token");
    expect(getStoredToken()).toBe("jwt-demo-token");

    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(jsonResponse({ status: "ok", database: "ok" }));

    const health = await api.getHealth();
    expect(health.status).toBe("ok");
    const [, init] = fetchSpy.mock.calls[0];
    const headers = init?.headers as Headers;
    expect(headers.get("Authorization")).toBe("Bearer jwt-demo-token");

    setStoredToken(null);
    expect(getStoredToken()).toBeNull();
  });

  it("propaga el campo detail ante errores HTTP JSON y usa mensaje por defecto si no es JSON", async () => {
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(jsonResponse({ detail: "Credenciales inválidas." }, 401))
      .mockResolvedValueOnce(new Response("Service Unavailable", { status: 503 }));

    await expect(api.login("a@b.com", "bad")).rejects.toThrow("Credenciales inválidas.");
    await expect(api.getSystemStatus()).rejects.toThrow("Error HTTP 503");
  });

  it("envía X-Bootstrap-Token al inicializar administrador y maneja 204 sin cuerpo", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        jsonResponse({
          access_token: "tok-1",
          token_type: "bearer",
          user: { id: "u1", email: "admin@qa.example", full_name: "Admin", role: "admin", is_active: true, created_at: "" },
        })
      )
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(new Response("", { status: 200 }));

    const boot = await api.bootstrapAdmin("admin@qa.example", "Admin", "StrongPass!123", "boot-tok");
    expect(boot.access_token).toBe("tok-1");
    const [, bootInit] = fetchSpy.mock.calls[0];
    expect((bootInit?.headers as Headers).get("X-Bootstrap-Token")).toBe("boot-tok");

    await expect(api.deleteProject("p1")).resolves.toBeUndefined();
    await expect(api.deleteEnvVar("p1", "SECRET_KEY")).resolves.toBeUndefined();
  });

  it("construye rutas, query strings y métodos HTTP para proyectos, auditorías, hallazgos, informes e historial", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/logs/download")) {
        return new Response("log-line-1\n", { status: 200 });
      }
      if (url.includes("/pdf")) {
        return new Response(new Blob(["%PDF-1.4"]), { status: 200 });
      }
      return jsonResponse({});
    });

    await api.getRegistrationStatus();
    await api.getMe();
    await api.listUsers();
    await api.createUser({ email: "e@x.com", full_name: "E", password: "StrongPassword!1", role: "auditor" });
    await api.resolveGitHubRepo("acme/app");
    await api.listProjects();
    await api.createProject({ name: "App" });
    await api.updateProject("p1", { target_branch: "develop" });
    await api.detectProject("p1");
    await api.listEnvVars("p1");
    await api.upsertEnvVar("p1", { key: "K", value: "V", is_secret: true, is_required: true });
    await api.listBusinessRules("p1");
    await api.createBusinessRule("p1", { module: "m", description: "d", expected_behavior: "e", is_critical: true });
    await api.updateBusinessRule("p1", "r1", { confirmed_by_user: true });
    await api.deleteBusinessRule("p1", "r1");
    await api.listAudits();
    await api.listAudits("p1");
    await api.createAudit({ project_id: "p1" });
    await api.getAuditDetail("a1");
    await api.runAuditPlanning("a1");
    await api.runAuditExecution("a1");
    await api.confirmAuditRules("a1");
    await api.cancelAudit("a1");
    await api.pauseAudit("a1");
    await api.resumeAudit("a1");
    await api.getAuditProgress("a1");
    await api.listFindings({ project_id: "p1", audit_id: "a1", severity: "critical", status: "open", finding_kind: "confirmed_bug" });
    await api.listFindings();
    await api.getFindingDetail("f1");
    await api.updateFindingStatus("f1", "verified");
    await api.listReports();
    await api.getReportByAudit("a1");
    await api.getQualityGate("a1");
    await api.generateReport("a1");
    await api.getProjectHistory("p1");
    await api.compareAudits("a1", "a2");
    await api.listValidationRuns();
    await api.runValidationBench();

    const logText = await api.downloadAuditLogs("a1");
    expect(logText).toBe("log-line-1\n");

    const pdfBlob = await api.downloadReportPdf("a1");
    expect(pdfBlob).toBeInstanceOf(Blob);

    const calledUrls = fetchSpy.mock.calls.map(([u]) => String(u));
    expect(calledUrls).toContain("/api/v1/reports/audits/a1/gate");
    expect(calledUrls).toContain("/api/v1/audits?project_id=p1");
    expect(calledUrls).toContain(
      "/api/v1/findings?project_id=p1&audit_id=a1&severity=critical&status=open&finding_kind=confirmed_bug"
    );
  });

  it("maneja errores al descargar logs y PDF", async () => {
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response("", { status: 404 }))
      .mockResolvedValueOnce(new Response("", { status: 500 }));

    await expect(api.downloadAuditLogs("a1")).rejects.toThrow("Error HTTP 404");
    await expect(api.downloadReportPdf("a1")).rejects.toThrow("Error HTTP 500");
  });
});
