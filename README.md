# QA Studio

Plataforma inteligente de auditoría, pruebas y control de calidad de software.

## Estado actual: Hito 0 (Cimientos del proyecto)

Estructura del monorepo:

- `backend/` — Plano de control en Python 3.12 + FastAPI + Pydantic v2 + SQLAlchemy 2.0 + Alembic.
- `frontend/` — Interfaz empresarial en React + TypeScript + Vite + Tailwind CSS + Lucide Icons.
- `runner/` — Configuración del plano de ejecución aislado (gVisor / contenedor sin privilegios, Sección 13).
- `validation_app/` — Reservado para la aplicación con errores sembrados (Sección 15, Hito 7).
- `infra/` — `docker-compose.dev.yml`, `docker-compose.prod.yml` y plantillas de entorno.
- `docs/` — Documentación de arquitectura, modelo de seguridad y decisiones (ADRs).

## Seguridad y aislamiento

- El backend de control **nunca** ejecuta código de terceros ni monta `/var/run/docker.sock`.
- En producción, el `runner/` debe desplegarse en un nodo Linux con runtime reforzado (`runsc` / gVisor o microVM).
- `ALLOW_UNSANDBOXED_DEV_RUNNER` está en `false` por defecto.
