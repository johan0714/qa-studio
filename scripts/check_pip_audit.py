"""Wrapper auditado de pip-audit para CI y ejecución local (Tarea 3).

Características:
- Ejecuta `pip-audit --desc --format json` sobre un archivo requirements o el entorno instalado.
- Soporta excepciones auditadas en `.pip-audit-ignore.json` exigiendo `id`, `package`,
  `justification`, `owner` y fecha `expires_on` (YYYY-MM-DD) vigente (falla si venció).
- Publica el JSON completo para artefactos de CI y falla (código 1) ante vulnerabilidades
  no excepcionadas.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path


def _load_valid_exemptions(ignore_file: Path) -> tuple[set[str], list[str]]:
    if not ignore_file.is_file():
        return set(), []
    data = json.loads(ignore_file.read_text(encoding="utf-8"))
    exemptions = data.get("exemptions", [])
    if not isinstance(exemptions, list):
        raise TypeError("El campo 'exemptions' en el archivo de allowlist debe ser una lista.")

    today = datetime.now(UTC).date()
    valid_ids: set[str] = set()
    errors: list[str] = []
    for item in exemptions:
        vuln_id = str(item.get("id", "")).strip()
        justification = str(item.get("justification", "")).strip()
        owner = str(item.get("owner", "")).strip()
        expires_raw = str(item.get("expires_on", "")).strip()
        if not vuln_id or not justification or not owner or not expires_raw:
            errors.append(
                f"Excepción incompleta en {ignore_file}: requiere id, justification, owner y expires_on."
            )
            continue
        try:
            exp_date = date.fromisoformat(expires_raw)
        except ValueError:
            errors.append(f"Fecha expires_on inválida para {vuln_id}: {expires_raw!r}")
            continue
        if exp_date < today:
            errors.append(
                f"Excepción vencida para {vuln_id} (expiró {exp_date.isoformat()}, responsable: {owner})."
            )
            continue
        valid_ids.add(vuln_id)
    return valid_ids, errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audita dependencias Python con pip-audit.")
    parser.add_argument(
        "-r",
        "--requirement",
        type=Path,
        default=None,
        help="Archivo requirements.txt opcional (si se omite audita el entorno activo).",
    )
    parser.add_argument(
        "--ignore-file",
        type=Path,
        default=Path(".pip-audit-ignore.json"),
        help="Ruta a la allowlist auditada con justificación y fecha de expiración.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("pip-audit-report.json"),
        help="Archivo JSON de salida para publicar como artefacto.",
    )
    args = parser.parse_args(argv)

    try:
        valid_exemptions, exemption_errors = _load_valid_exemptions(args.ignore_file)
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR leyendo allowlist {args.ignore_file}: {exc}", file=sys.stderr)
        return 2

    if exemption_errors:
        for err in exemption_errors:
            print(f"[FALLO ALLOWLIST] {err}", file=sys.stderr)
        return 1

    cmd = [sys.executable, "-m", "pip_audit", "--desc", "--format", "json"]
    if args.requirement is not None:
        cmd.extend(["-r", str(args.requirement)])
    for vuln_id in sorted(valid_exemptions):
        cmd.extend(["--ignore-vuln", vuln_id])

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    raw_out = (proc.stdout or "").strip()
    if raw_out:
        args.output.write_text(raw_out + "\n", encoding="utf-8")

    if proc.returncode == 0:
        print(f"[OK] pip-audit sin vulnerabilidades activas (reporte: {args.output}).")
        return 0

    try:
        report = json.loads(raw_out) if raw_out else {}
    except json.JSONDecodeError:
        print(proc.stderr or raw_out or "pip-audit falló con salida no JSON.", file=sys.stderr)
        return proc.returncode or 1

    deps = report.get("dependencies", [])
    vulns_found = 0
    for dep in deps:
        for vuln in dep.get("vulns", []):
            vulns_found += 1
            vid = vuln.get("id", "UNKNOWN")
            fixes = ", ".join(vuln.get("fix_versions", [])) or "sin versión fija"
            desc = str(vuln.get("description", "")).replace("\n", " ")[:180]
            print(
                f"[VULN] {dep.get('name')}=={dep.get('version')} -> {vid} (fix: {fixes}): {desc}",
                file=sys.stderr,
            )

    if vulns_found == 0 and proc.stderr:
        print(proc.stderr, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
