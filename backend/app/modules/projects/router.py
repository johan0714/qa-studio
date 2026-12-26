import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.security import decrypt_secret, encrypt_secret
from app.db.models import (
    AIConsentLog,
    Audit,
    AuditEvent,
    AuditPhase,
    Evidence,
    Finding,
    Functionality,
    PlatformAuditLog,
    Project,
    ProjectBusinessRule,
    ProjectEnvVar,
    Report,
    TestCase,
    TestRun,
    User,
    UserRole,
)
from app.db.session import get_db
from app.modules.auth.dependencies import get_current_user, require_roles
from app.modules.auth.ownership import get_owned_project_or_404
from app.modules.github.router import resolve_token_for_installation
from app.modules.github.service import (
    GitHubIntegrationError,
    fetch_repo_tree,
    parse_github_repo,
)
from app.modules.projects.detector import detect_stack_from_files
from app.modules.projects.schemas import (
    ProjectBusinessRuleCreate,
    ProjectBusinessRuleResponse,
    ProjectBusinessRuleUpdate,
    ProjectCreate,
    ProjectDetectResponse,
    ProjectEnvVarResponse,
    ProjectEnvVarUpsert,
    ProjectResponse,
    ProjectUpdate,
)

router = APIRouter(prefix="/projects", tags=["projects"])


def _compute_is_configured(project: Project) -> bool:
    return bool(
        project.repo_owner
        and project.repo_name
        and project.target_branch
        and project.language
        and project.run_cmd
    )


def _env_var_to_response(item: ProjectEnvVar) -> ProjectEnvVarResponse:
    if item.is_secret:
        preview = "••••••••"
    else:
        raw = decrypt_secret(item.encrypted_value)
        preview = raw if len(raw) <= 32 else f"{raw[:29]}..."
    return ProjectEnvVarResponse(
        id=item.id,
        key=item.key,
        is_secret=item.is_secret,
        is_required=item.is_required,
        has_value=bool(item.encrypted_value),
        masked_preview=preview,
        created_at=item.created_at,
    )


@router.get("", response_model=list[ProjectResponse])
def list_projects(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[ProjectResponse]:
    projects = db.scalars(
        select(Project)
        .where(Project.owner_id == current_user.id)
        .order_by(Project.updated_at.desc())
    ).all()
    return [ProjectResponse.model_validate(p) for p in projects]


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> ProjectResponse:
    repo_owner = ""
    repo_name = ""
    if payload.repository.strip():
        try:
            parsed = parse_github_repo(payload.repository)
            repo_owner = parsed.owner
            repo_name = parsed.repo
        except GitHubIntegrationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    project = Project(
        owner_id=current_user.id,
        name=payload.name.strip(),
        description=payload.description.strip(),
        github_installation_id=payload.github_installation_id,
        repo_owner=repo_owner,
        repo_name=repo_name,
        default_branch=payload.default_branch.strip(),
        target_branch=payload.target_branch.strip(),
        language=payload.language.strip(),
        framework=payload.framework.strip(),
        app_type=payload.app_type.strip(),
        database_engine=payload.database_engine.strip(),
        install_cmd=payload.install_cmd.strip(),
        run_cmd=payload.run_cmd.strip(),
        test_cmd=payload.test_cmd.strip(),
        port=payload.port,
        special_instructions=payload.special_instructions.strip(),
    )
    project.is_configured = _compute_is_configured(project)
    db.add(project)
    db.flush()

    db.add(
        PlatformAuditLog(
            actor_user_id=current_user.id,
            action="project.create",
            resource_type="project",
            resource_id=str(project.id),
            metadata_json={"name": project.name, "repo": f"{repo_owner}/{repo_name}".strip("/")},
        )
    )
    db.commit()
    db.refresh(project)
    return ProjectResponse.model_validate(project)


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(
    project_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ProjectResponse:
    return ProjectResponse.model_validate(get_owned_project_or_404(db, project_id, current_user))


@router.patch("/{project_id}", response_model=ProjectResponse)
def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> ProjectResponse:
    project = get_owned_project_or_404(db, project_id, current_user)
    data = payload.model_dump(exclude_unset=True)

    if "repository" in data:
        repo_value = (data.pop("repository") or "").strip()
        if repo_value:
            try:
                parsed = parse_github_repo(repo_value)
            except GitHubIntegrationError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
                ) from exc
            project.repo_owner = parsed.owner
            project.repo_name = parsed.repo
        else:
            project.repo_owner = ""
            project.repo_name = ""

    for field, value in data.items():
        setattr(project, field, value.strip() if isinstance(value, str) else value)

    project.is_configured = _compute_is_configured(project)
    db.add(
        PlatformAuditLog(
            actor_user_id=current_user.id,
            action="project.update",
            resource_type="project",
            resource_id=str(project.id),
            metadata_json={"fields": list(payload.model_dump(exclude_unset=True).keys())},
        )
    )
    db.commit()
    db.refresh(project)
    return ProjectResponse.model_validate(project)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> None:
    project = get_owned_project_or_404(db, project_id, current_user)
    audit_ids = list(db.scalars(select(Audit.id).where(Audit.project_id == project.id)).all())

    if audit_ids:
        db.execute(delete(AIConsentLog).where(AIConsentLog.audit_id.in_(audit_ids)))
        db.execute(delete(Evidence).where(Evidence.audit_id.in_(audit_ids)))
        db.execute(delete(Finding).where(Finding.audit_id.in_(audit_ids)))
        db.execute(delete(TestRun).where(TestRun.audit_id.in_(audit_ids)))
        db.execute(delete(TestCase).where(TestCase.audit_id.in_(audit_ids)))
        db.execute(delete(Functionality).where(Functionality.audit_id.in_(audit_ids)))
        db.execute(delete(AuditEvent).where(AuditEvent.audit_id.in_(audit_ids)))
        db.execute(delete(AuditPhase).where(AuditPhase.audit_id.in_(audit_ids)))
        db.execute(delete(Report).where(Report.audit_id.in_(audit_ids)))
        db.execute(delete(Audit).where(Audit.id.in_(audit_ids)))

    db.execute(delete(Finding).where(Finding.project_id == project.id))
    db.add(
        PlatformAuditLog(
            actor_user_id=current_user.id,
            action="project.delete",
            resource_type="project",
            resource_id=str(project.id),
            metadata_json={"name": project.name, "deleted_audits": len(audit_ids)},
        )
    )
    db.delete(project)
    db.commit()


@router.get("/{project_id}/env-vars", response_model=list[ProjectEnvVarResponse])
def list_env_vars(
    project_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[ProjectEnvVarResponse]:
    get_owned_project_or_404(db, project_id, current_user)
    items = db.scalars(
        select(ProjectEnvVar)
        .where(ProjectEnvVar.project_id == project_id)
        .order_by(ProjectEnvVar.key.asc())
    ).all()
    return [_env_var_to_response(item) for item in items]


@router.put("/{project_id}/env-vars", response_model=ProjectEnvVarResponse)
def upsert_env_var(
    project_id: uuid.UUID,
    payload: ProjectEnvVarUpsert,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> ProjectEnvVarResponse:
    get_owned_project_or_404(db, project_id, current_user)
    existing = db.scalar(
        select(ProjectEnvVar).where(
            ProjectEnvVar.project_id == project_id,
            ProjectEnvVar.key == payload.key,
        )
    )
    encrypted = encrypt_secret(payload.value)
    if existing is not None:
        existing.encrypted_value = encrypted
        existing.is_secret = payload.is_secret
        existing.is_required = payload.is_required
        record = existing
    else:
        record = ProjectEnvVar(
            project_id=project_id,
            key=payload.key,
            encrypted_value=encrypted,
            is_secret=payload.is_secret,
            is_required=payload.is_required,
        )
        db.add(record)

    # Nunca se registra el valor de la variable en la bitácora.
    db.add(
        PlatformAuditLog(
            actor_user_id=current_user.id,
            action="project.env_var.upsert",
            resource_type="project",
            resource_id=str(project_id),
            metadata_json={"key": payload.key, "is_secret": payload.is_secret},
        )
    )
    db.commit()
    db.refresh(record)
    return _env_var_to_response(record)


@router.delete("/{project_id}/env-vars/{key}", status_code=status.HTTP_204_NO_CONTENT)
def delete_env_var(
    project_id: uuid.UUID,
    key: str,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> None:
    get_owned_project_or_404(db, project_id, current_user)
    existing = db.scalar(
        select(ProjectEnvVar).where(
            ProjectEnvVar.project_id == project_id,
            ProjectEnvVar.key == key,
        )
    )
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Variable no encontrada.")
    db.add(
        PlatformAuditLog(
            actor_user_id=current_user.id,
            action="project.env_var.delete",
            resource_type="project",
            resource_id=str(project_id),
            metadata_json={"key": key},
        )
    )
    db.delete(existing)
    db.commit()


@router.get("/{project_id}/business-rules", response_model=list[ProjectBusinessRuleResponse])
def list_business_rules(
    project_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[ProjectBusinessRuleResponse]:
    get_owned_project_or_404(db, project_id, current_user)
    rules = db.scalars(
        select(ProjectBusinessRule)
        .where(ProjectBusinessRule.project_id == project_id)
        .order_by(ProjectBusinessRule.created_at.asc())
    ).all()
    return [ProjectBusinessRuleResponse.model_validate(r) for r in rules]


@router.post(
    "/{project_id}/business-rules",
    response_model=ProjectBusinessRuleResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_business_rule(
    project_id: uuid.UUID,
    payload: ProjectBusinessRuleCreate,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> ProjectBusinessRuleResponse:
    get_owned_project_or_404(db, project_id, current_user)
    rule = ProjectBusinessRule(
        project_id=project_id,
        module=payload.module.strip(),
        description=payload.description.strip(),
        expected_behavior=payload.expected_behavior.strip(),
        is_critical=payload.is_critical,
        confirmed_by_user=payload.confirmed_by_user,
        confirmed_at=datetime.now(UTC) if payload.confirmed_by_user else None,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return ProjectBusinessRuleResponse.model_validate(rule)


@router.patch(
    "/{project_id}/business-rules/{rule_id}",
    response_model=ProjectBusinessRuleResponse,
)
def update_business_rule(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    payload: ProjectBusinessRuleUpdate,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> ProjectBusinessRuleResponse:
    get_owned_project_or_404(db, project_id, current_user)
    rule = db.get(ProjectBusinessRule, rule_id)
    if rule is None or rule.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Regla de negocio no encontrada."
        )
    data = payload.model_dump(exclude_unset=True)
    if "confirmed_by_user" in data:
        confirmed = bool(data.pop("confirmed_by_user"))
        rule.confirmed_by_user = confirmed
        rule.confirmed_at = datetime.now(UTC) if confirmed else None
    for field, value in data.items():
        setattr(rule, field, value.strip() if isinstance(value, str) else value)
    db.commit()
    db.refresh(rule)
    return ProjectBusinessRuleResponse.model_validate(rule)


@router.delete("/{project_id}/business-rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_business_rule(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> None:
    get_owned_project_or_404(db, project_id, current_user)
    rule = db.get(ProjectBusinessRule, rule_id)
    if rule is None or rule.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Regla de negocio no encontrada."
        )
    db.delete(rule)
    db.commit()


@router.post("/{project_id}/detect", response_model=ProjectDetectResponse)
def detect_project_config(
    project_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> ProjectDetectResponse:
    project = get_owned_project_or_404(db, project_id, current_user)
    if not project.repo_owner or not project.repo_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El proyecto no tiene un repositorio GitHub conectado.",
        )

    try:
        token = resolve_token_for_installation(db, project.github_installation_id)
        tree = fetch_repo_tree(
            project.repo_owner,
            project.repo_name,
            project.target_branch,
            token=token,
        )
    except GitHubIntegrationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    detected = detect_stack_from_files(tree["files"])
    for field in (
        "language",
        "framework",
        "app_type",
        "database_engine",
        "install_cmd",
        "run_cmd",
        "test_cmd",
    ):
        if not getattr(project, field) and detected.get(field):
            setattr(project, field, detected[field])
    if project.port is None and detected.get("port") is not None:
        project.port = detected["port"]

    project.detected_config = {
        **detected,
        "last_detected_commit_sha": tree["commit_sha"],
        "last_detected_branch": tree["branch"],
    }
    project.is_configured = _compute_is_configured(project)

    db.add(
        PlatformAuditLog(
            actor_user_id=current_user.id,
            action="project.detect",
            resource_type="project",
            resource_id=str(project.id),
            metadata_json={"branch": tree["branch"], "commit_sha": tree["commit_sha"]},
        )
    )
    db.commit()
    db.refresh(project)

    return ProjectDetectResponse(
        project=ProjectResponse.model_validate(project),
        commit_sha=tree["commit_sha"],
        branch=tree["branch"],
        detected=detected,
        missing_fields=detected["missing_fields"],
        truncated_tree=tree["truncated"],
    )
