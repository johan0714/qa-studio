import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import create_access_token, hash_password, verify_password
from app.db.models import PlatformAuditLog, User, UserRole
from app.db.session import get_db
from app.modules.auth.bootstrap import (
    BootstrapAlreadyCompletedError,
    bootstrap_initial_admin,
    is_system_bootstrapped,
)
from app.modules.auth.dependencies import get_current_user, require_roles
from app.modules.auth.schemas import (
    AdminUserCreateRequest,
    TokenResponse,
    UserLoginRequest,
    UserRegisterRequest,
    UserResponse,
)

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/registration-status")
def get_registration_status(db: Annotated[Session, Depends(get_db)]) -> dict:
    """Informa estado del registro público (siempre cerrado) y del bootstrap controlado."""
    settings = get_settings()
    bootstrapped = is_system_bootstrapped(db)
    return {
        "public_registration_open": False,
        "bootstrap_required": not bootstrapped,
        "bootstrap_token_configured": len(settings.bootstrap_token) >= 24,
    }


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(
    payload: UserRegisterRequest,
    db: Annotated[Session, Depends(get_db)],
) -> TokenResponse:
    """El registro público está permanentemente deshabilitado (Fase 2).

    Nunca se debe otorgar el rol administrador a través de un registro público abierto.
    La inicialización del administrador inicial ocurre exclusivamente mediante el proceso
    de bootstrap controlado (`POST /api/v1/auth/bootstrap` con `X-Bootstrap-Token` o CLI
    `python -m app.modules.auth.bootstrap_admin`), y las cuentas adicionales las crea un
    administrador en `POST /api/v1/auth/users`.
    """
    _ = payload, db
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=(
            "El registro público está deshabilitado. La inicialización del administrador "
            "requiere el proceso controlado de bootstrap y las cuentas nuevas las crea un administrador."
        ),
    )


@router.post("/bootstrap", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def bootstrap_admin_endpoint(
    payload: UserRegisterRequest,
    db: Annotated[Session, Depends(get_db)],
    x_bootstrap_token: Annotated[str | None, Header(alias="X-Bootstrap-Token")] = None,
) -> TokenResponse:
    """Inicialización atómica y controlada del único administrador inicial."""
    settings = get_settings()
    expected = settings.bootstrap_token
    if len(expected) < 24:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Bootstrap por API deshabilitado: configura BOOTSTRAP_TOKEN (>= 24 caracteres) "
                "o utiliza el CLI `python -m app.modules.auth.bootstrap_admin`."
            ),
        )
    if not x_bootstrap_token or not hmac.compare_digest(x_bootstrap_token, expected):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Token de bootstrap inválido o ausente.",
        )

    try:
        user = bootstrap_initial_admin(
            db,
            email=payload.email,
            full_name=payload.full_name,
            password=payload.password,
            method="api_bootstrap",
        )
    except BootstrapAlreadyCompletedError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    token = create_access_token(subject=str(user.id), role=user.role.value)
    return TokenResponse(access_token=token, user=UserResponse.model_validate(user))


@router.post("/users", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def admin_create_user(
    payload: AdminUserCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    admin_user: Annotated[User, Depends(require_roles(UserRole.admin))],
) -> UserResponse:
    existing = db.scalar(select(User).where(User.email == payload.email.lower()))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe una cuenta registrada con ese correo.",
        )

    user = User(
        email=payload.email.lower(),
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        role=payload.role,
        is_active=True,
    )
    db.add(user)
    db.flush()

    db.add(
        PlatformAuditLog(
            actor_user_id=admin_user.id,
            action="auth.user.create",
            resource_type="user",
            resource_id=str(user.id),
            metadata_json={"email": user.email, "role": user.role.value},
        )
    )
    db.commit()
    db.refresh(user)
    return UserResponse.model_validate(user)


@router.get("/users", response_model=list[UserResponse])
def admin_list_users(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(require_roles(UserRole.admin))],
) -> list[UserResponse]:
    users = db.scalars(select(User).order_by(User.created_at.asc())).all()
    return [UserResponse.model_validate(u) for u in users]


@router.post("/login", response_model=TokenResponse)
def login(
    payload: UserLoginRequest,
    db: Annotated[Session, Depends(get_db)],
) -> TokenResponse:
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenciales inválidas.",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="La cuenta está desactivada.",
        )

    db.add(
        PlatformAuditLog(
            actor_user_id=user.id,
            action="auth.login",
            resource_type="user",
            resource_id=str(user.id),
            metadata_json={},
        )
    )
    db.commit()

    token = create_access_token(subject=str(user.id), role=user.role.value)
    return TokenResponse(access_token=token, user=UserResponse.model_validate(user))


@router.get("/me", response_model=UserResponse)
def me(current_user: Annotated[User, Depends(get_current_user)]) -> UserResponse:
    return UserResponse.model_validate(current_user)
