import type {
  AuthResponse,
  HealthResponse,
  SystemStatusResponse,
  User,
  UserRole,
} from "../types/system";
import type {
  GitHubResolveResponse,
  Project,
  ProjectBusinessRule,
  ProjectDetectResponse,
  ProjectEnvVar,
} from "../types/project";
import type { Audit, AuditDetail } from "../types/audit";
import type { Finding, FindingDetail, FindingStatus } from "../types/finding";
import type { AuditProgress, AuditReport, QualityGateResponse } from "../types/report";
import type { ValidationRunItem } from "../features/validation/ValidationView";
import type { AuditComparison, ProjectHistoryItem } from "../features/history/HistoryView";

const TOKEN_KEY = "qa_studio_access_token";

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setStoredToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getStoredToken();
  const headers = new Headers(init.headers);
  if (!headers.has("Content-Type") && init.body) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const response = await fetch(path, { ...init, headers });
  if (!response.ok) {
    let detail = `Error HTTP ${response.status}`;
    try {
      const body = (await response.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // mantener mensaje por defecto
    }
    throw new Error(detail);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  const text = await response.text();
  if (!text) {
    return undefined as T;
  }
  return JSON.parse(text) as T;
}

export const api = {
  getHealth: () => request<HealthResponse>("/api/v1/health"),
  getSystemStatus: () => request<SystemStatusResponse>("/api/v1/system/status"),
  getRegistrationStatus: () =>
    request<{
      public_registration_open: boolean;
      bootstrap_required?: boolean;
      bootstrap_token_configured?: boolean;
    }>("/api/v1/auth/registration-status"),
  bootstrapAdmin: (
    email: string,
    full_name: string,
    password: string,
    bootstrapToken: string
  ) =>
    request<AuthResponse>("/api/v1/auth/bootstrap", {
      method: "POST",
      headers: { "X-Bootstrap-Token": bootstrapToken },
      body: JSON.stringify({ email, full_name, password }),
    }),
  login: (email: string, password: string) =>
    request<AuthResponse>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  getMe: () => request<User>("/api/v1/auth/me"),
  listUsers: () => request<User[]>("/api/v1/auth/users"),
  createUser: (payload: {
    email: string;
    full_name: string;
    password: string;
    role: UserRole;
  }) =>
    request<User>("/api/v1/auth/users", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  resolveGitHubRepo: (repository: string) =>
    request<GitHubResolveResponse>("/api/v1/github/resolve", {
      method: "POST",
      body: JSON.stringify({ repository }),
    }),
  listProjects: () => request<Project[]>("/api/v1/projects"),
  createProject: (payload: Record<string, unknown>) =>
    request<Project>("/api/v1/projects", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateProject: (projectId: string, payload: Record<string, unknown>) =>
    request<Project>(`/api/v1/projects/${projectId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteProject: (projectId: string) =>
    request<void>(`/api/v1/projects/${projectId}`, { method: "DELETE" }),
  detectProject: (projectId: string) =>
    request<ProjectDetectResponse>(`/api/v1/projects/${projectId}/detect`, {
      method: "POST",
    }),
  listEnvVars: (projectId: string) =>
    request<ProjectEnvVar[]>(`/api/v1/projects/${projectId}/env-vars`),
  upsertEnvVar: (
    projectId: string,
    payload: { key: string; value: string; is_secret: boolean; is_required: boolean }
  ) =>
    request<ProjectEnvVar>(`/api/v1/projects/${projectId}/env-vars`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteEnvVar: (projectId: string, key: string) =>
    request<void>(`/api/v1/projects/${projectId}/env-vars/${encodeURIComponent(key)}`, {
      method: "DELETE",
    }),
  listBusinessRules: (projectId: string) =>
    request<ProjectBusinessRule[]>(`/api/v1/projects/${projectId}/business-rules`),
  createBusinessRule: (
    projectId: string,
    payload: { module: string; description: string; expected_behavior: string; is_critical: boolean }
  ) =>
    request<ProjectBusinessRule>(`/api/v1/projects/${projectId}/business-rules`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateBusinessRule: (
    projectId: string,
    ruleId: string,
    payload: { confirmed_by_user?: boolean; is_critical?: boolean }
  ) =>
    request<ProjectBusinessRule>(`/api/v1/projects/${projectId}/business-rules/${ruleId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteBusinessRule: (projectId: string, ruleId: string) =>
    request<void>(`/api/v1/projects/${projectId}/business-rules/${ruleId}`, {
      method: "DELETE",
    }),
  listAudits: (projectId?: string) =>
    request<Audit[]>(
      projectId ? `/api/v1/audits?project_id=${encodeURIComponent(projectId)}` : "/api/v1/audits"
    ),
  createAudit: (payload: Record<string, unknown>) =>
    request<AuditDetail>("/api/v1/audits", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getAuditDetail: (auditId: string) => request<AuditDetail>(`/api/v1/audits/${auditId}`),
  runAuditPlanning: (auditId: string) =>
    request<AuditDetail>(`/api/v1/audits/${auditId}/run-planning`, { method: "POST" }),
  runAuditExecution: (auditId: string) =>
    request<AuditDetail>(`/api/v1/audits/${auditId}/run-execution`, { method: "POST" }),
  confirmAuditRules: (auditId: string) =>
    request<AuditDetail>(`/api/v1/audits/${auditId}/confirm-rules`, {
      method: "POST",
      body: JSON.stringify({ confirm_all_pending: true }),
    }),
  cancelAudit: (auditId: string) =>
    request<AuditDetail>(`/api/v1/audits/${auditId}/cancel`, { method: "POST" }),
  pauseAudit: (auditId: string) =>
    request<AuditDetail>(`/api/v1/audits/${auditId}/pause`, { method: "POST" }),
  resumeAudit: (auditId: string) =>
    request<AuditDetail>(`/api/v1/audits/${auditId}/resume`, { method: "POST" }),
  listFindings: (params?: {
    project_id?: string;
    audit_id?: string;
    severity?: string;
    status?: string;
    finding_kind?: string;
  }) => {
    const qs = new URLSearchParams();
    if (params?.project_id) qs.set("project_id", params.project_id);
    if (params?.audit_id) qs.set("audit_id", params.audit_id);
    if (params?.severity) qs.set("severity", params.severity);
    if (params?.status) qs.set("status", params.status);
    if (params?.finding_kind) qs.set("finding_kind", params.finding_kind);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<Finding[]>(`/api/v1/findings${suffix}`);
  },
  getFindingDetail: (findingId: string) => request<FindingDetail>(`/api/v1/findings/${findingId}`),
  updateFindingStatus: (findingId: string, status: FindingStatus) =>
    request<Finding>(`/api/v1/findings/${findingId}`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),
  getAuditProgress: (auditId: string) =>
    request<AuditProgress>(`/api/v1/audits/${auditId}/progress`),
  downloadAuditLogs: async (auditId: string): Promise<string> => {
    const token = getStoredToken();
    const res = await fetch(`/api/v1/audits/${auditId}/logs/download`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) throw new Error(`Error HTTP ${res.status} al descargar registros.`);
    return res.text();
  },
  listReports: () => request<AuditReport[]>("/api/v1/reports"),
  getReportByAudit: (auditId: string) =>
    request<AuditReport>(`/api/v1/reports/audits/${auditId}`),
  getQualityGate: (auditId: string) =>
    request<QualityGateResponse>(`/api/v1/reports/audits/${auditId}/gate`),
  generateReport: (auditId: string) =>
    request<AuditReport>(`/api/v1/reports/audits/${auditId}/generate`, { method: "POST" }),
  downloadReportPdf: async (auditId: string): Promise<Blob> => {
    const token = getStoredToken();
    const res = await fetch(`/api/v1/reports/audits/${auditId}/pdf?t=${Date.now()}`, {
      cache: "no-store",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) throw new Error(`Error HTTP ${res.status} al exportar PDF.`);
    return res.blob();
  },
  getProjectHistory: (projectId: string) =>
    request<ProjectHistoryItem[]>(`/api/v1/history/projects/${projectId}`),
  compareAudits: (baseAuditId: string, targetAuditId: string) =>
    request<AuditComparison>(
      `/api/v1/history/compare?base_audit_id=${encodeURIComponent(baseAuditId)}&target_audit_id=${encodeURIComponent(targetAuditId)}`
    ),
  listValidationRuns: () => request<ValidationRunItem[]>("/api/v1/validation-bench/runs"),
  runValidationBench: () =>
    request<ValidationRunItem>("/api/v1/validation-bench/run", { method: "POST" }),
};
