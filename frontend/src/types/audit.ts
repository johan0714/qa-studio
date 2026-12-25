export type AuditStatus =
  | "queued"
  | "running"
  | "paused"
  | "awaiting_confirmation"
  | "completed"
  | "failed"
  | "cancelled";

export type PhaseStatus =
  | "pending"
  | "running"
  | "completed"
  | "failed"
  | "skipped"
  | "not_in_scope";

export interface Audit {
  id: string;
  project_id: string;
  audit_type: string;
  branch: string;
  commit_sha: string;
  status: AuditStatus;
  current_phase: number;
  config_snapshot: Record<string, unknown>;
  timeout_seconds: number;
  verdict: string | null;
  verdict_reason: string;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
}

export interface AuditPhase {
  id: string;
  phase_number: number;
  name: string;
  status: PhaseStatus;
  started_at: string | null;
  finished_at: string | null;
  summary: Record<string, unknown>;
}

export interface Functionality {
  id: string;
  module: string;
  name: string;
  description: string;
  origin: "code_detected" | "runtime_verified";
  is_critical: boolean;
  result: "works" | "partial" | "failed" | "not_tested";
}

export interface TestCase {
  id: string;
  functionality_id: string | null;
  category: string;
  title: string;
  preconditions: string;
  inputs: Record<string, unknown>;
  expected_result: string;
  requires_rule_confirmation: boolean;
  rule_confirmed: boolean;
  runner_type: "playwright" | "pytest" | "api" | "static";
}

export interface AuditEvent {
  id: number;
  phase_number: number;
  level: string;
  event_type: string;
  message: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface AuditDetail {
  audit: Audit;
  phases: AuditPhase[];
  functionalities: Functionality[];
  test_cases: TestCase[];
  events: AuditEvent[];
}
