export type UserRole = "admin" | "auditor" | "viewer";

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
  created_at: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user: User;
}

export interface HealthResponse {
  status: "ok" | "degraded";
  service: string;
  version: string;
  database: "ok" | "error";
}

export interface SystemStatusResponse {
  milestone: string;
  environment: string;
  sandbox: {
    configured_runtime: string;
    allow_unsandboxed_dev_runner: boolean;
    runner_configured?: boolean;
    runner_reachable?: boolean;
    runtime_detected?: boolean;
    runtime_registered?: boolean;
    runtime_tested?: boolean;
    ready_for_production?: boolean;
    ready: boolean;
    note: string;
  };
  github_app: {
    configured: boolean;
  };
  ai_provider: {
    provider: string;
    configured: boolean;
  };
  implemented_modules: string[];
}
