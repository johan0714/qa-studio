"""Herramienta explícita de inspección y recuperación de propiedad (`Project.owner_id`).

Política de seguridad (Fase 3):
- Nunca reasigna ciegamente proyectos con `owner_id IS NULL` al primer administrador.
- Solo recupera propiedad automáticamente cuando existe evidencia verificable e inequívoca:
  1) Registro `PlatformAuditLog(action='project.create', resource_id=str(project.id))` con `actor_user_id` existente.
  2) Autor único en `Audit.created_by` para todas las auditorías de ese proyecto (usuario existente).
- Si no hay evidencia inequívoca, el proyecto queda marcado como `unresolved` hasta que un
  administrador autorice explícitamente su asignación mediante `--assign <project_id>=<email>`.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Audit, PlatformAuditLog, Project, User
from app.db.session import SessionLocal


@dataclass(frozen=True)
class OwnerEvidence:
    owner_id: uuid.UUID
    source: str


def inspect_orphan_projects(db: Session) -> list[Project]:
    """Devuelve todos los proyectos con `owner_id IS NULL`."""
    return list(
        db.scalars(
            select(Project).where(Project.owner_id.is_(None)).order_by(Project.created_at.asc())
        ).all()
    )


def infer_verifiable_owner(db: Session, project_id: uuid.UUID) -> OwnerEvidence | None:
    """Intenta determinar el propietario únicamente mediante evidencia verificable en la BD."""
    create_log = db.scalar(
        select(PlatformAuditLog)
        .where(
            PlatformAuditLog.action == "project.create",
            PlatformAuditLog.resource_type == "project",
            PlatformAuditLog.resource_id == str(project_id),
            PlatformAuditLog.actor_user_id.is_not(None),
        )
        .order_by(PlatformAuditLog.created_at.asc())
    )
    if create_log is not None and create_log.actor_user_id is not None:
        actor = db.get(User, create_log.actor_user_id)
        if actor is not None:
            return OwnerEvidence(owner_id=actor.id, source="platform_audit_log")

    creator_ids = {
        uid
        for uid in db.scalars(
            select(Audit.created_by).where(
                Audit.project_id == project_id,
                Audit.created_by.is_not(None),
            )
        ).all()
        if uid is not None
    }
    if len(creator_ids) == 1:
        sole_creator_id = next(iter(creator_ids))
        user = db.get(User, sole_creator_id)
        if user is not None:
            return OwnerEvidence(owner_id=user.id, source="audit_created_by")

    return None


def recover_orphan_projects(
    db: Session,
    *,
    dry_run: bool = False,
    explicit_assignments: dict[uuid.UUID, str] | None = None,
    actor_user_id: uuid.UUID | None = None,
) -> dict:
    """Ejecuta backfill seguro de `projects.owner_id` sin asignaciones ciegas."""
    orphans = inspect_orphan_projects(db)
    assignments = explicit_assignments or {}
    recovered: list[dict] = []
    unresolved: list[dict] = []

    for project in orphans:
        chosen_owner_id: uuid.UUID | None = None
        source = ""

        if project.id in assignments:
            target_email = assignments[project.id].strip().lower()
            target_user = db.scalar(select(User).where(User.email == target_email))
            if target_user is None:
                raise ValueError(
                    f"No existe usuario '{target_email}' para la asignación explícita del proyecto {project.id}."
                )
            chosen_owner_id = target_user.id
            source = "explicit_admin_assignment"
        else:
            evidence = infer_verifiable_owner(db, project.id)
            if evidence is not None:
                chosen_owner_id = evidence.owner_id
                source = evidence.source

        if chosen_owner_id is None:
            unresolved.append(
                {
                    "project_id": str(project.id),
                    "name": project.name,
                    "repo": f"{project.repo_owner}/{project.repo_name}".strip("/"),
                    "reason": "Sin evidencia inequívoca de propietario; requiere --assign explícito.",
                }
            )
            continue

        recovered.append(
            {
                "project_id": str(project.id),
                "name": project.name,
                "owner_id": str(chosen_owner_id),
                "source": source,
            }
        )
        if not dry_run:
            project.owner_id = chosen_owner_id
            db.add(
                PlatformAuditLog(
                    actor_user_id=actor_user_id or chosen_owner_id,
                    action="project.owner.recovered",
                    resource_type="project",
                    resource_id=str(project.id),
                    metadata_json={
                        "assigned_owner_id": str(chosen_owner_id),
                        "source": source,
                    },
                )
            )

    if not dry_run and recovered:
        db.commit()

    return {
        "dry_run": dry_run,
        "total_orphans_before": len(orphans),
        "recovered": recovered,
        "unresolved": unresolved,
        "remaining_orphans": len(orphans) if dry_run else len(unresolved),
    }


def _parse_assignments(items: list[str]) -> dict[uuid.UUID, str]:
    parsed: dict[uuid.UUID, str] = {}
    for raw in items:
        if "=" not in raw:
            raise ValueError(f"Formato inválido para --assign '{raw}'. Usa <project_uuid>=<email>.")
        pid_str, email = raw.split("=", 1)
        parsed[uuid.UUID(pid_str.strip())] = email.strip().lower()
    return parsed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspección y recuperación administrativa segura de projects.owner_id."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Muestra qué proyectos pueden recuperarse por evidencia y cuáles requieren asignación explícita.",
    )
    parser.add_argument(
        "--assign",
        action="append",
        default=[],
        help="Asignación administrativa explícita con formato <project_uuid>=<owner_email>.",
    )
    args = parser.parse_args(argv)

    try:
        explicit = _parse_assignments(args.assign)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    with SessionLocal() as db:
        try:
            summary = recover_orphan_projects(
                db, dry_run=args.dry_run, explicit_assignments=explicit
            )
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

    print(
        f"Huérfanos encontrados: {summary['total_orphans_before']} | "
        f"Recuperados: {len(summary['recovered'])} | "
        f"Sin resolver: {len(summary['unresolved'])}"
    )
    for item in summary["recovered"]:
        print(f"  [OK] {item['project_id']} ({item['name']}) -> {item['owner_id']} ({item['source']})")
    for item in summary["unresolved"]:
        print(f"  [PENDIENTE] {item['project_id']} ({item['name']}): {item['reason']}")
    return 0 if len(summary["unresolved"]) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
