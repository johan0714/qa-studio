import hashlib
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.core.config import get_settings
from app.modules.sandbox.redaction import redact_secrets


@dataclass(frozen=True)
class StoredEvidenceBlob:
    storage_key: str
    size_bytes: int
    sha256_hash: str
    is_redacted: bool


class LocalEvidenceStorage:
    """Almacenamiento local seguro con nombres UUID y verificación de integridad SHA-256."""

    def __init__(self, base_dir: str | None = None) -> None:
        settings = get_settings()
        self.base_path = Path(base_dir or settings.evidence_local_dir).resolve()
        self.base_path.mkdir(parents=True, exist_ok=True)

    def _safe_resolve(self, storage_key: str) -> Path:
        candidate = (self.base_path / storage_key).resolve()
        if self.base_path not in candidate.parents and candidate != self.base_path:
            raise ValueError("Ruta de evidencia inválida (intento de path traversal bloqueado).")
        return candidate

    def save_text(
        self,
        audit_id: str,
        content: str,
        extension: str = "log",
        extra_secrets: tuple[str, ...] = (),
    ) -> StoredEvidenceBlob:
        sanitized = redact_secrets(content, extra_secrets=extra_secrets)
        raw = sanitized.encode("utf-8")
        return self.save_bytes(audit_id=audit_id, data=raw, extension=extension, is_redacted=True)

    def save_bytes(
        self,
        audit_id: str,
        data: bytes,
        extension: str = "bin",
        is_redacted: bool = True,
    ) -> StoredEvidenceBlob:
        clean_ext = "".join(ch for ch in extension.lower() if ch.isalnum()) or "bin"
        key = f"{audit_id}/{uuid.uuid4().hex}.{clean_ext}"
        target = self._safe_resolve(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        return StoredEvidenceBlob(
            storage_key=key,
            size_bytes=len(data),
            sha256_hash=digest,
            is_redacted=is_redacted,
        )

    def read_bytes(self, storage_key: str, expected_sha256: str | None = None) -> bytes:
        target = self._safe_resolve(storage_key)
        if not target.is_file():
            raise FileNotFoundError("Archivo de evidencia no encontrado.")
        data = target.read_bytes()
        if expected_sha256 is not None:
            actual = hashlib.sha256(data).hexdigest()
            if actual != expected_sha256:
                raise ValueError("Integridad de evidencia comprometida: el hash SHA-256 no coincide.")
        return data
