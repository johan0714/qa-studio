export type FindingKind = "confirmed_bug" | "potential_risk" | "recommendation";
export type FindingSeverity = "critical" | "high" | "medium" | "low";
export type FindingStatus = "open" | "in_progress" | "fixed" | "verified" | "discarded";

export interface Evidence {
  id: string;
  audit_id: string;
  test_run_id: string | null;
  finding_id: string | null;
  evidence_type: string;
  storage_key: string;
  mime_type: string;
  size_bytes: number;
  sha256_hash: string;
  is_redacted: boolean;
  created_at: string;
}

export interface Finding {
  id: string;
  code: string;
  audit_id: string;
  project_id: string;
  test_run_id: string | null;
  module: string;
  functionality_name: string;
  finding_kind: FindingKind;
  severity: FindingSeverity;
  status: FindingStatus;
  title: string;
  description: string;
  expected_result: string;
  actual_result: string;
  repro_steps: string;
  technical_log_redacted: string;
  probable_cause: string;
  suggested_fix: string;
  plain_explanation: string;
  fingerprint: string;
  created_at: string;
  updated_at: string;
}

export interface FindingDetail {
  finding: Finding;
  evidences: Evidence[];
}
