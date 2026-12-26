import enum
import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class UserRole(str, enum.Enum):
    admin = "admin"
    auditor = "auditor"
    viewer = "viewer"


class AuditStatus(str, enum.Enum):
    queued = "queued"
    running = "running"
    paused = "paused"
    awaiting_confirmation = "awaiting_confirmation"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"


class AuditVerdict(str, enum.Enum):
    approved = "approved"
    approved_with_conditions = "approved_with_conditions"
    not_approved = "not_approved"


class PhaseStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    completed = "completed"
    failed = "failed"
    skipped = "skipped"
    not_in_scope = "not_in_scope"


class FunctionalityOrigin(str, enum.Enum):
    code_detected = "code_detected"
    runtime_verified = "runtime_verified"


class FunctionalityResult(str, enum.Enum):
    works = "works"
    partial = "partial"
    failed = "failed"
    not_tested = "not_tested"


class TestRunnerType(str, enum.Enum):
    playwright = "playwright"
    pytest = "pytest"
    api = "api"
    static = "static"


class TestRunStatus(str, enum.Enum):
    passed = "passed"
    failed = "failed"
    error = "error"
    skipped = "skipped"
    not_run = "not_run"


class FindingKind(str, enum.Enum):
    confirmed_bug = "confirmed_bug"
    potential_risk = "potential_risk"
    recommendation = "recommendation"


class FindingSeverity(str, enum.Enum):
    critical = "critical"
    high = "high"
    medium = "medium"
    low = "low"


class FindingStatus(str, enum.Enum):
    open = "open"
    in_progress = "in_progress"
    fixed = "fixed"
    verified = "verified"
    discarded = "discarded"


class EvidenceType(str, enum.Enum):
    screenshot = "screenshot"
    log = "log"
    api_response = "api_response"
    console_error = "console_error"
    db_query = "db_query"
    metric = "metric"


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False, default="")
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(Enum(UserRole), nullable=False, default=UserRole.auditor)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class SystemBootstrapState(Base):
    __tablename__ = "system_bootstrap_state"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    singleton_key: Mapped[str] = mapped_column(
        String(40), unique=True, nullable=False, default="initial_admin"
    )
    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    method: Mapped[str] = mapped_column(String(40), nullable=False, default="cli_bootstrap")
    bootstrapped_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GitHubInstallation(Base):
    __tablename__ = "github_installations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    installation_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    account_login: Mapped[str] = mapped_column(String(120), nullable=False)
    account_type: Mapped[str] = mapped_column(String(40), nullable=False, default="Organization")
    permissions_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    github_installation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("github_installations.id", ondelete="SET NULL"), nullable=True
    )
    repo_owner: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    repo_name: Mapped[str] = mapped_column(String(150), nullable=False, default="")
    default_branch: Mapped[str] = mapped_column(String(120), nullable=False, default="main")
    target_branch: Mapped[str] = mapped_column(String(120), nullable=False, default="main")
    language: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    framework: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    app_type: Mapped[str] = mapped_column(String(80), nullable=False, default="web")
    database_engine: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    install_cmd: Mapped[str] = mapped_column(Text, nullable=False, default="")
    run_cmd: Mapped[str] = mapped_column(Text, nullable=False, default="")
    test_cmd: Mapped[str] = mapped_column(Text, nullable=False, default="")
    port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    special_instructions: Mapped[str] = mapped_column(Text, nullable=False, default="")
    detected_config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    is_configured: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    env_vars: Mapped[list["ProjectEnvVar"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    business_rules: Mapped[list["ProjectBusinessRule"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    audits: Mapped[list["Audit"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class ProjectEnvVar(Base):
    __tablename__ = "project_env_vars"
    __table_args__ = (UniqueConstraint("project_id", "key", name="uq_project_env_key"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    key: Mapped[str] = mapped_column(String(120), nullable=False)
    encrypted_value: Mapped[str] = mapped_column(Text, nullable=False)
    is_secret: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    project: Mapped[Project] = relationship(back_populates="env_vars")


class ProjectBusinessRule(Base):
    __tablename__ = "project_business_rules"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    module: Mapped[str] = mapped_column(String(120), nullable=False, default="general")
    description: Mapped[str] = mapped_column(Text, nullable=False)
    expected_behavior: Mapped[str] = mapped_column(Text, nullable=False)
    is_critical: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    confirmed_by_user: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    project: Mapped[Project] = relationship(back_populates="business_rules")


class Audit(Base):
    __tablename__ = "audits"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    audit_type: Mapped[str] = mapped_column(String(40), nullable=False, default="complete")
    branch: Mapped[str] = mapped_column(String(120), nullable=False)
    commit_sha: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    status: Mapped[AuditStatus] = mapped_column(
        Enum(AuditStatus), nullable=False, default=AuditStatus.queued, index=True
    )
    current_phase: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    config_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=600)
    verdict: Mapped[AuditVerdict | None] = mapped_column(Enum(AuditVerdict), nullable=True)
    verdict_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    project: Mapped[Project] = relationship(back_populates="audits")
    phases: Mapped[list["AuditPhase"]] = relationship(
        back_populates="audit", cascade="all, delete-orphan"
    )
    report: Mapped["Report | None"] = relationship(
        back_populates="audit", uselist=False, cascade="all, delete-orphan"
    )


class AuditPhase(Base):
    __tablename__ = "audit_phases"
    __table_args__ = (UniqueConstraint("audit_id", "phase_number", name="uq_audit_phase_number"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    audit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("audits.id", ondelete="CASCADE"), nullable=False
    )
    phase_number: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[PhaseStatus] = mapped_column(
        Enum(PhaseStatus), nullable=False, default=PhaseStatus.pending
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    summary: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    audit: Mapped[Audit] = relationship(back_populates="phases")


class Functionality(Base):
    __tablename__ = "functionalities"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    audit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True
    )
    module: Mapped[str] = mapped_column(String(120), nullable=False, default="general")
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    origin: Mapped[FunctionalityOrigin] = mapped_column(
        Enum(FunctionalityOrigin), nullable=False, default=FunctionalityOrigin.code_detected
    )
    is_critical: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    result: Mapped[FunctionalityResult] = mapped_column(
        Enum(FunctionalityResult), nullable=False, default=FunctionalityResult.not_tested
    )


class TestCase(Base):
    __tablename__ = "test_cases"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    audit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True
    )
    functionality_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("functionalities.id", ondelete="SET NULL"), nullable=True
    )
    category: Mapped[str] = mapped_column(String(40), nullable=False, default="normal")
    title: Mapped[str] = mapped_column(String(250), nullable=False)
    preconditions: Mapped[str] = mapped_column(Text, nullable=False, default="")
    inputs: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    expected_result: Mapped[str] = mapped_column(Text, nullable=False, default="")
    requires_rule_confirmation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rule_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    runner_type: Mapped[TestRunnerType] = mapped_column(
        Enum(TestRunnerType), nullable=False, default=TestRunnerType.pytest
    )


class TestRun(Base):
    __tablename__ = "test_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    audit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True
    )
    test_case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("test_cases.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[TestRunStatus] = mapped_column(
        Enum(TestRunStatus), nullable=False, default=TestRunStatus.not_run
    )
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actual_result: Mapped[str] = mapped_column(Text, nullable=False, default="")
    metrics: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Finding(Base):
    __tablename__ = "findings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    audit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    test_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("test_runs.id", ondelete="SET NULL"), nullable=True
    )
    module: Mapped[str] = mapped_column(String(120), nullable=False, default="general")
    functionality_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    finding_kind: Mapped[FindingKind] = mapped_column(
        Enum(FindingKind), nullable=False, default=FindingKind.confirmed_bug
    )
    severity: Mapped[FindingSeverity] = mapped_column(
        Enum(FindingSeverity), nullable=False, default=FindingSeverity.medium
    )
    status: Mapped[FindingStatus] = mapped_column(
        Enum(FindingStatus), nullable=False, default=FindingStatus.open
    )
    title: Mapped[str] = mapped_column(String(250), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    expected_result: Mapped[str] = mapped_column(Text, nullable=False, default="")
    actual_result: Mapped[str] = mapped_column(Text, nullable=False, default="")
    repro_steps: Mapped[str] = mapped_column(Text, nullable=False, default="")
    technical_log_redacted: Mapped[str] = mapped_column(Text, nullable=False, default="")
    probable_cause: Mapped[str] = mapped_column(Text, nullable=False, default="")
    suggested_fix: Mapped[str] = mapped_column(Text, nullable=False, default="")
    fingerprint: Mapped[str] = mapped_column(String(64), index=True, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Evidence(Base):
    __tablename__ = "evidences"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    audit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True
    )
    test_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("test_runs.id", ondelete="SET NULL"), nullable=True
    )
    finding_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("findings.id", ondelete="SET NULL"), nullable=True
    )
    evidence_type: Mapped[EvidenceType] = mapped_column(Enum(EvidenceType), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sha256_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    is_redacted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_audit_id_id", "audit_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    audit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("audits.id", ondelete="CASCADE"), nullable=False
    )
    phase_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    level: Mapped[str] = mapped_column(String(20), nullable=False, default="info")
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Report(Base):
    __tablename__ = "reports"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    audit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("audits.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    verdict: Mapped[AuditVerdict] = mapped_column(Enum(AuditVerdict), nullable=False)
    summary_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    not_tested_critical_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    open_critical_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pdf_storage_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    audit: Mapped[Audit] = relationship(back_populates="report")


class AIConsentLog(Base):
    __tablename__ = "ai_consent_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    audit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("audits.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    provider: Mapped[str] = mapped_column(String(60), nullable=False)
    scope_summary: Mapped[str] = mapped_column(Text, nullable=False)
    redacted_items_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    approved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PlatformAuditLog(Base):
    __tablename__ = "platform_audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(80), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ValidationRun(Base):
    __tablename__ = "validation_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    engine_version: Mapped[str] = mapped_column(String(40), nullable=False)
    seed_app_version: Mapped[str] = mapped_column(String(40), nullable=False)
    seeded_bugs_total: Mapped[int] = mapped_column(Integer, nullable=False)
    detected_true_positives: Mapped[int] = mapped_column(Integer, nullable=False)
    missed_false_negatives: Mapped[int] = mapped_column(Integer, nullable=False)
    false_positives: Mapped[int] = mapped_column(Integer, nullable=False)
    metrics_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
