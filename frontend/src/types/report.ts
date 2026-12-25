export type AuditVerdict = "approved" | "approved_with_conditions" | "not_approved";

export interface AuditProgress {
  audit_id: string;
  status: string;
  current_phase: number;
  branch: string;
  commit_sha: string;
  started_at: string | null;
  finished_at: string | null;
  elapsed_seconds: number;
  planned_tests: number;
  executed_tests: number;
  passed_tests: number;
  failed_tests: number;
  pending_tests: number;
  findings_count: number;
  critical_findings_count: number;
  progress_percent: number | null;
}

export interface ReportSummary {
  disclaimer: string;
  project: {
    id: string;
    name: string;
    repository: string;
    branch: string;
    commit_sha: string;
  };
  verdict: AuditVerdict;
  verdict_reason: string;
  test_matrix: {
    planned: number;
    executed: number;
    passed: number;
    failed: number;
    not_run: number;
  };
  functionalities_inventory: Array<{
    module: string;
    name: string;
    origin: string;
    is_critical: boolean;
    result: string;
  }>;
  untested_functionalities: string[];
  findings_summary: {
    total: number;
    by_severity: Record<string, number>;
    by_kind: Record<string, number>;
    items: Array<{
      code: string;
      title: string;
      severity: string;
      kind: string;
      status: string;
      module: string;
      suggested_fix: string;
      plain_explanation?: string;
    }>;
  };
  evidences_count: number;
  phases_coverage: Array<{
    phase_number: number;
    name: string;
    status: string;
  }>;
  not_executed_sections_note: string[];
}

export interface AuditReport {
  id: string;
  audit_id: string;
  verdict: AuditVerdict;
  summary_json: ReportSummary;
  not_tested_critical_count: number;
  open_critical_count: number;
  pdf_storage_key: string | null;
  generated_at: string;
}
