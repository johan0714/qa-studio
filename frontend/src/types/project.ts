export interface GitHubBranchInfo {
  name: string;
  commit_sha: string;
}

export interface GitHubResolveResponse {
  owner: string;
  repo: string;
  default_branch: string;
  is_private: boolean;
  description: string;
  language: string;
  branches: GitHubBranchInfo[];
}

export interface Project {
  id: string;
  name: string;
  description: string;
  github_installation_id: string | null;
  repo_owner: string;
  repo_name: string;
  default_branch: string;
  target_branch: string;
  language: string;
  framework: string;
  app_type: string;
  database_engine: string;
  install_cmd: string;
  run_cmd: string;
  test_cmd: string;
  port: number | null;
  special_instructions: string;
  detected_config: Record<string, unknown>;
  is_configured: boolean;
  created_at: string;
  updated_at: string;
}

export interface ProjectEnvVar {
  id: string;
  key: string;
  is_secret: boolean;
  is_required: boolean;
  has_value: boolean;
  masked_preview: string;
  created_at: string;
}

export interface ProjectBusinessRule {
  id: string;
  project_id: string;
  module: string;
  description: string;
  expected_behavior: string;
  is_critical: boolean;
  confirmed_by_user: boolean;
  confirmed_at: string | null;
  created_at: string;
}

export interface ProjectDetectResponse {
  project: Project;
  commit_sha: string;
  branch: string;
  detected: Record<string, unknown>;
  missing_fields: string[];
  truncated_tree: boolean;
}
