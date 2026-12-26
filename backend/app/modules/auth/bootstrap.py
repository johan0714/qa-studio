"""Bootstrap controlado y atómico del administrador inicial (Fase 2).

Garantiza mediante restricción UNIQUE en base de datos (`system_bootstrap_state.singleton_key`)
que únicamente pueda inicializarse un administrador inicial, incluso bajo solicitudes concurrentes
o en instalaciones existentes actualizadas.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.models import PlatformAuditLog, SystemBootstrapState, User, UserRole

SINGLETON_KEY = "initial_admin"


class BootstrapAlreadyCompletedError(RuntimeError):
    """El sistema ya cuenta con un administrador inicial o fue inicializado previamente."""


def is_system_bootstrapped(db: Session) -> bool:
    """Devuelve True si existe registro de bootstrap o ya existe al menos un administrador."""
    state_exists = db.scalar(
        select(SystemBootstrapState.id).where(SystemBootstrapState.singleton_key == SINGLETON_KEY)
    )
    if state_exists is not None:
        return True
    admin_count = (
        db.scalar(select(func.count(User.id)).where(User.role == UserRole.admin)) or 0
    )
    return admin_count > 0


def bootstrap_initial_admin(
    db: Session,
    *,
    email: str,
    full_name: str,
    password: str,
    method: str = "cli_bootstrap",
) -> User:
    """Crea de forma atómica el único administrador inicial autorizado.

    Protecciones:
    1. Rechaza si ya existe `SystemBootstrapState(singleton_key='initial_admin')` o un `User(role=admin)`.
    2. Inserta el usuario y la fila singleton en la MISMA transacción.
    3. Ante condiciones de carrera simultáneas, la restricción UNIQUE de BD hace fallar
       la segunda transacción con `IntegrityError`, revierte el usuario duplicado y lanza
       `BootstrapAlreadyCompletedError`.
    4. Registra el evento `auth.admin.bootstrap` sin almacenar contraseña ni tokens.
    """
    normalized_email = email.strip().lower()
    cleaned_name = full_name.strip()
    if len(password) < 10:
        raise ValueError("La contraseña del administrador inicial debe tener al menos 10 caracteres.")
    if not cleaned_name:
        raise ValueError("El nombre completo del administrador inicial es obligatorio.")

    if is_system_bootstrapped(db):
        raise BootstrapAlreadyCompletedError(
            "El sistema ya fue inicializado con un administrador; el bootstrap solo puede ejecutarse una vez."
        )

    existing_email = db.scalar(select(User.id).where(User.email == normalized_email))
    if existing_email is not None:
        raise BootstrapAlreadyCompletedError(
            "Ya existe un usuario registrado con ese correo electrónico."
        )

    password_hashed = hash_password(password)
    try:
        user = User(
            email=normalized_email,
            full_name=cleaned_name,
            password_hash=password_hashed,
            role=UserRole.admin,
            is_active=True,
        )
        db.add(user)
        db.flush()

        db.add(
            SystemBootstrapState(
                singleton_key=SINGLETON_KEY,
                admin_user_id=user.id,
                method=method,
            )
        )
        db.add(
            PlatformAuditLog(
                actor_user_id=user.id,
                action="auth.admin.bootstrap",
                resource_type="system_bootstrap",
                resource_id=str(user.id),
                metadata_json={"email": user.email, "method": method, "role": UserRole.admin.value},
            )
        )
        db.commit()
        db.refresh(user)
        return user
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise BootstrapAlreadyCompletedError(
            "Inicialización rechazada por conflicto atómico: el administrador inicial ya fue creado."
        ) from exc
