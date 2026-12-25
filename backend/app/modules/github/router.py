import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import GitHubInstallation, PlatformAuditLog, User, UserRole
from app.db.session import get_db
from app.modules.auth.dependencies import get_current_user, require_roles
from app.modules.github.schemas import (
    GitHubInstallationCreate,
    GitHubInstallationResponse,
    GitHubResolveRequest,
    GitHubResolveResponse,
)
from app.modules.github.service import (
    GitHubIntegrationError,
    fetch_repo_info,
    get_installation_token,
    is_github_app_configured,
    parse_github_repo,
)

router = APIRouter(prefix="/github", tags=["github"])


@router.get("/status")
def github_status() -> dict:
    return {
        "github_app_configured": is_github_app_configured(),
        "public_repos_supported": True,
        "read_only_enforced": True,
    }


@router.get("/installations", response_model=list[GitHubInstallationResponse])
def list_installations(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> list[GitHubInstallationResponse]:
    items = db.scalars(
        select(GitHubInstallation)
        .where(GitHubInstallation.revoked_at.is_(None))
        .order_by(GitHubInstallation.created_at.desc())
    ).all()
    return [GitHubInstallationResponse.model_validate(item) for item in items]


@router.post(
    "/installations",
    response_model=GitHubInstallationResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_installation(
    payload: GitHubInstallationCreate,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> GitHubInstallationResponse:
    existing = db.scalar(
        select(GitHubInstallation).where(
            GitHubInstallation.installation_id == payload.installation_id
        )
    )
    if existing is not None:
        existing.account_login = payload.account_login.strip()
        existing.account_type = payload.account_type.strip()
        existing.permissions_json = payload.permissions_json
        existing.revoked_at = None
        record = existing
    else:
        record = GitHubInstallation(
            installation_id=payload.installation_id,
            account_login=payload.account_login.strip(),
            account_type=payload.account_type.strip(),
            permissions_json=payload.permissions_json,
        )
        db.add(record)
        db.flush()

    db.add(
        PlatformAuditLog(
            actor_user_id=current_user.id,
            action="github.installation.upsert",
            resource_type="github_installation",
            resource_id=str(record.id),
            metadata_json={"account_login": record.account_login},
        )
    )
    db.commit()
    db.refresh(record)
    return GitHubInstallationResponse.model_validate(record)


def resolve_token_for_installation(
    db: Session, installation_uuid: uuid.UUID | None
) -> str | None:
    if installation_uuid is None:
        return None
    inst = db.get(GitHubInstallation, installation_uuid)
    if inst is None or inst.revoked_at is not None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La instalación de GitHub indicada no existe o fue revocada.",
        )
    if not is_github_app_configured():
        return None
    return get_installation_token(inst.installation_id)


@router.post("/resolve", response_model=GitHubResolveResponse)
def resolve_repository(
    payload: GitHubResolveRequest,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> GitHubResolveResponse:
    try:
        parsed = parse_github_repo(payload.repository)
        token = resolve_token_for_installation(db, payload.github_installation_id)
        info = fetch_repo_info(parsed.owner, parsed.repo, token=token)
    except GitHubIntegrationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return GitHubResolveResponse.model_validate(info)
