"""CLI controlado para inicializar el único administrador inicial de QA Studio.

Uso seguro (sin contraseñas en el repositorio ni en argumentos de línea de comandos):
    python -m app.modules.auth.bootstrap_admin --email admin@empresa.com --full-name "Admin QA"
    # O pasando la contraseña por variable de entorno efímera:
    python -m app.modules.auth.bootstrap_admin --email admin@empresa.com --full-name "Admin QA" --password-env QA_INITIAL_ADMIN_PASSWORD
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from app.db.session import SessionLocal
from app.modules.auth.bootstrap import (
    BootstrapAlreadyCompletedError,
    bootstrap_initial_admin,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inicialización atómica y controlada del administrador inicial de QA Studio."
    )
    parser.add_argument("--email", required=True, help="Correo electrónico del administrador inicial.")
    parser.add_argument("--full-name", required=True, help="Nombre completo del administrador.")
    parser.add_argument(
        "--password-env",
        default="",
        help="Nombre de la variable de entorno que contiene la contraseña (evita exponerla en ps/history).",
    )
    args = parser.parse_args(argv)

    if args.password_env:
        password = os.environ.get(args.password_env, "")
        if not password:
            print(f"ERROR: la variable de entorno '{args.password_env}' está vacía.", file=sys.stderr)
            return 2
    else:
        password = getpass.getpass("Contraseña del administrador inicial (mínimo 10 caracteres): ")
        confirm = getpass.getpass("Confirma la contraseña: ")
        if password != confirm:
            print("ERROR: las contraseñas no coinciden.", file=sys.stderr)
            return 2

    with SessionLocal() as db:
        try:
            user = bootstrap_initial_admin(
                db,
                email=args.email,
                full_name=args.full_name,
                password=password,
                method="cli_bootstrap",
            )
        except (BootstrapAlreadyCompletedError, ValueError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

    print(f"OK: administrador inicial creado ({user.email}, id={user.id}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
