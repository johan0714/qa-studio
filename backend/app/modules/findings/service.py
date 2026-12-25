import hashlib
import re
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Finding, Project


def compute_finding_fingerprint(
    project_id: uuid.UUID,
    module: str,
    functionality_name: str,
    title: str,
) -> str:
    raw = f"{project_id}|{module.strip().lower()}|{functionality_name.strip().lower()}|{title.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_finding_code(db: Session, project: Project) -> str:
    letters = re.sub(r"[^A-Za-z0-9]", "", project.name.upper())[:4] or "PRJ"
    existing_count = db.scalar(
        select(func.count(Finding.id)).where(Finding.project_id == project.id)
    ) or 0
    seq = existing_count + 1
    while True:
        candidate = f"QA-{letters}-{seq:04d}"
        clash = db.scalar(select(Finding.id).where(Finding.code == candidate))
        if clash is None:
            return candidate
        seq += 1
