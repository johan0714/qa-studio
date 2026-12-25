import io
import re
import tarfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx
import jwt

from app.core.config import get_settings

GITHUB_API_BASE = "https://api.github.com"
_OWNER_REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


@dataclass(frozen=True)
class ParsedRepo:
    owner: str
    repo: str

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.repo}"


class GitHubIntegrationError(Exception):
    """Error controlado al consultar la API de GitHub."""


def parse_github_repo(raw: str) -> ParsedRepo:
    """Valida y extrae owner/repo aceptando solo github.com (previene SSRF)."""
    value = raw.strip()
    if not value:
        raise GitHubIntegrationError("La referencia del repositorio no puede estar vacía.")

    if "://" in value:
        parsed = urlparse(value)
        if parsed.scheme not in {"https", "http"}:
            raise GitHubIntegrationError("Esquema de URL no permitido.")
        host = (parsed.hostname or "").lower()
        if host not in {"github.com", "www.github.com"}:
            raise GitHubIntegrationError("Solo se permiten repositorios alojados en github.com.")
        parts = [p for p in parsed.path.split("/") if p]
    else:
        parts = [p for p in value.split("/") if p]

    if len(parts) < 2:
        raise GitHubIntegrationError("Usa el formato 'owner/repo' o 'https://github.com/owner/repo'.")

    owner = parts[0]
    repo = parts[1].removesuffix(".git")
    if not _OWNER_REPO_RE.match(owner) or not _REPO_NAME_RE.match(repo):
        raise GitHubIntegrationError("Nombre de organización o repositorio inválido.")
    return ParsedRepo(owner=owner, repo=repo)


def is_github_app_configured() -> bool:
    settings = get_settings()
    return bool(settings.github_app_id and settings.github_app_private_key_path)


def _create_app_jwt() -> str:
    settings = get_settings()
    if not is_github_app_configured():
        raise GitHubIntegrationError("La GitHub App no está configurada en este entorno.")
    key_path = Path(settings.github_app_private_key_path)
    if not key_path.is_file():
        raise GitHubIntegrationError("No se encontró el archivo de clave privada de la GitHub App.")
    private_key = key_path.read_text(encoding="utf-8")
    now = int(time.time())
    payload = {"iat": now - 60, "exp": now + 540, "iss": settings.github_app_id}
    return jwt.encode(payload, private_key, algorithm="RS256")


def get_installation_token(installation_id: int, timeout: float = 15.0) -> str:
    """Obtiene un token efímero de instalación (solo lectura si la App así está configurada)."""
    app_jwt = _create_app_jwt()
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {app_jwt}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    url = f"{GITHUB_API_BASE}/app/installations/{installation_id}/access_tokens"
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, headers=headers)
    except httpx.HTTPError as exc:
        raise GitHubIntegrationError(f"Error de red al autenticar con GitHub App: {exc}") from exc

    if resp.status_code != 201:
        raise GitHubIntegrationError(
            f"GitHub rechazó la solicitud de token de instalación (HTTP {resp.status_code})."
        )
    token = resp.json().get("token")
    if not token:
        raise GitHubIntegrationError("GitHub no devolvió un token de instalación válido.")
    return str(token)


def _build_headers(token: str | None = None) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "QA-Studio/0.1",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def fetch_repo_info(
    owner: str,
    repo: str,
    token: str | None = None,
    timeout: float = 15.0,
) -> dict:
    """Consulta metadatos básicos y ramas de un repositorio (solo lectura)."""
    headers = _build_headers(token)
    try:
        with httpx.Client(timeout=timeout) as client:
            repo_resp = client.get(f"{GITHUB_API_BASE}/repos/{owner}/{repo}", headers=headers)
            if repo_resp.status_code == 404:
                raise GitHubIntegrationError(
                    "Repositorio no encontrado o privado sin instalación de GitHub App."
                )
            if repo_resp.status_code == 403:
                raise GitHubIntegrationError("Acceso denegado o límite de tasa alcanzado en GitHub.")
            if repo_resp.status_code != 200:
                raise GitHubIntegrationError(f"Error al consultar repositorio (HTTP {repo_resp.status_code}).")
            repo_data = repo_resp.json()

            branches_resp = client.get(
                f"{GITHUB_API_BASE}/repos/{owner}/{repo}/branches",
                params={"per_page": 100},
                headers=headers,
            )
            branches = []
            if branches_resp.status_code == 200:
                branches = [
                    {
                        "name": item["name"],
                        "commit_sha": item["commit"]["sha"],
                    }
                    for item in branches_resp.json()
                    if "name" in item and "commit" in item
                ]
    except httpx.HTTPError as exc:
        raise GitHubIntegrationError(f"Error de red al consultar GitHub: {exc}") from exc

    return {
        "owner": repo_data.get("owner", {}).get("login", owner),
        "repo": repo_data.get("name", repo),
        "default_branch": repo_data.get("default_branch", "main"),
        "is_private": bool(repo_data.get("private", False)),
        "description": repo_data.get("description") or "",
        "language": repo_data.get("language") or "",
        "branches": branches,
    }


def fetch_repo_tree(
    owner: str,
    repo: str,
    branch: str,
    token: str | None = None,
    timeout: float = 15.0,
) -> dict:
    """Obtiene el commit exacto y la lista de rutas del repositorio para detección."""
    headers = _build_headers(token)
    try:
        with httpx.Client(timeout=timeout) as client:
            branch_resp = client.get(
                f"{GITHUB_API_BASE}/repos/{owner}/{repo}/branches/{branch}",
                headers=headers,
            )
            if branch_resp.status_code != 200:
                raise GitHubIntegrationError(
                    f"No se pudo resolver la rama '{branch}' (HTTP {branch_resp.status_code})."
                )
            commit_sha = branch_resp.json()["commit"]["sha"]

            tree_resp = client.get(
                f"{GITHUB_API_BASE}/repos/{owner}/{repo}/git/trees/{commit_sha}",
                params={"recursive": "1"},
                headers=headers,
            )
            if tree_resp.status_code != 200:
                raise GitHubIntegrationError(
                    f"No se pudo obtener la estructura del repositorio (HTTP {tree_resp.status_code})."
                )
            tree_data = tree_resp.json()
            paths = [
                entry["path"]
                for entry in tree_data.get("tree", [])
                if entry.get("type") == "blob" and "path" in entry
            ]
    except httpx.HTTPError as exc:
        raise GitHubIntegrationError(f"Error de red al consultar GitHub: {exc}") from exc

    return {
        "branch": branch,
        "commit_sha": commit_sha,
        "truncated": bool(tree_data.get("truncated", False)),
        "files": paths,
    }


def download_repo_tarball(
    owner: str,
    repo: str,
    commit_sha: str,
    dest_dir: Path,
    token: str | None = None,
    timeout: float = 30.0,
) -> Path:
    """Descarga y extrae de forma segura (sin path traversal ni symlinks peligrosos) el tarball del commit exacto."""
    headers = _build_headers(token)
    url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/tarball/{commit_sha}"
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(url, headers=headers)
            if resp.status_code != 200:
                raise GitHubIntegrationError(
                    f"No se pudo descargar el tarball del commit {commit_sha[:10]} (HTTP {resp.status_code})."
                )
            archive_bytes = resp.content
    except httpx.HTTPError as exc:
        raise GitHubIntegrationError(f"Error de red al descargar tarball de GitHub: {exc}") from exc

    dest_root = dest_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)

    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as tf:
        members = tf.getmembers()
        # Quitar el directorio raíz generado por GitHub (<owner>-<repo>-<sha>/)
        for member in members:
            if member.issym() or member.islnk() or member.isdev():
                continue
            parts = Path(member.name).parts
            if len(parts) <= 1:
                continue
            rel_path = Path(*parts[1:])
            if rel_path.is_absolute() or ".." in rel_path.parts:
                continue
            target = (dest_root / rel_path).resolve()
            if dest_root not in target.parents and target != dest_root:
                continue
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                extracted = tf.extractfile(member)
                if extracted is not None:
                    target.write_bytes(extracted.read())

    return dest_root
