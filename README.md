# QA Studio

Plataforma modular de auditoría, pruebas automatizadas y control de calidad de software con ejecución aislada de código de terceros.

## Estado actual

Monolito modular operativo con plano de control (FastAPI + React/TypeScript) y plano de ejecución aislado (Docker + gVisor `runsc`):

- **Acceso y aislamiento multiusuario:** registro público cerrado tras el primer administrador (`POST /api/v1/auth/register`); los demás usuarios se crean exclusivamente por un administrador (`POST /api/v1/auth/users`). Cada usuario accede únicamente a sus propios proyectos, auditorías, hallazgos, evidencias, informes, historial y consentimientos de IA.
- **Módulo de proyectos y GitHub (solo lectura):** registro de proyectos, detección automática de stack y ramas, variables de entorno cifradas (Fernet) y reglas de negocio con confirmación explícita.
- **Motor de auditoría (F1–F11):**
  - **F1–F4:** reconocimiento del commit exacto, inventario de funcionalidades detectadas por código, verificación fail-closed del entorno aislado y planificación de pruebas (separando pruebas específicas por funcionalidad de suites globales).
  - **F5–F10:** descarga y copia obligatoria del commit al `/workspace` aislado (si falla, la auditoría termina `failed` y `NO APROBADO` con 0 pruebas), ejecución de `pytest` / `playwright`, analizadores reales de resistencia (F6), integridad de base de datos (F7), seguridad estática + Bandit (F8), experiencia de usuario y brechas funcionales (F10) y sondeo HTTP en staging efímero con métricas de latencia p50/p95 (F9).
  - **F11 e informes:** dictamen determinista (`APROBADO`, `APROBADO CON CONDICIONES` o `NO APROBADO` — nunca aprueba con fallas críticas abiertas, fallas de reglas de negocio críticas, fallos de carga de código o 0 pruebas efectivamente ejecutadas), explicación en lenguaje claro, exportación a PDF y endpoint CI/CD Quality Gate (`/api/v1/reports/audits/{audit_id}/gate`).
- **Historial, comparación y gobierno de IA:** comparación entre auditorías del mismo proyecto (hallazgos corregidos, nuevos y recurrentes) y sanitización previa con consentimiento explícito antes de enviar datos a proveedores de IA.
- **Banco de validación (`validation_app/`):** ejecuta el motor real (analizadores F6/F7/F8/F10 + prober HTTP F9) contra los 5 defectos sembrados en `validation_app/` y reporta con honestidad TP, FN, FP, precisión y recall (sin sondas escritas a mano).

## Estructura del repositorio

- `backend/` — Plano de control en Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.0, Alembic, Celery y ReportLab.
- `frontend/` — Interfaz en React, TypeScript, Vite, Tailwind CSS y Lucide Icons.
- `runner/` — Imagen endurecida (`runner/images/Dockerfile.base` con Python 3.12, pytest, ruff, bandit, Node.js 20, `@playwright/test` y Chromium), políticas de red y script de instalación Linux + gVisor (`runner/scripts/setup-linux-gvisor.sh`).
- `validation_app/` — Aplicación de referencia con 5 errores sembrados conocidos (`seeded_bugs.json`) para validar el motor real de QA Studio.
- `infra/` — `docker-compose.dev.yml`, `docker-compose.prod.yml` y plantillas de entorno.
- `docs/` — Decisiones de arquitectura (ADRs) y modelo de seguridad.

## Seguridad y aislamiento

- **Ejecución aislada obligatoria (fail-closed):** el plano de control nunca ejecuta código de terceros directamente ni monta `/var/run/docker.sock`. En Linux/WSL2 el runner utiliza `--runtime runsc` (gVisor), usuario sin privilegios (`65532:65532`), sistema de archivos `--read-only`, `--cap-drop ALL`, límites de CPU/RAM/PIDs/tiempo y `--network none`.
- **Exposición local segura:** los arrancadores escuchan únicamente en `127.0.0.1` (backend `127.0.0.1:8010`, frontend `127.0.0.1:5199`).
- **Redacción de secretos:** salidas, logs, evidencias y muestras enviadas a IA pasan por redacción de tokens, contraseñas y variables secretas del proyecto.
- `ALLOW_UNSANDBOXED_DEV_RUNNER` permanece en `false` por defecto.

## Puesta en marcha local

### 1. Backend (Python 3.12)

```bash
cd backend
python -m venv .venv
# Linux/WSL2: source .venv/bin/activate | Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload --host 127.0.0.1 --port 8010
```

### 2. Frontend (Node.js 20+)

```bash
cd frontend
npm install
npm run dev
```

La aplicación queda disponible en `http://127.0.0.1:5199/` (proxy `/api` hacia `http://127.0.0.1:8010`).

### 3. Runner aislado (Linux / WSL2 Ubuntu con Docker + gVisor)

```bash
bash runner/scripts/setup-linux-gvisor.sh
```

Para reconstruir la imagen incluyendo dependencias adicionales de un proyecto específico sin abrir red durante la auditoría:

```bash
docker build \
  --build-arg EXTRA_PIP_PACKAGES="paquete1 paquete2" \
  --build-arg EXTRA_NPM_PACKAGES="paquete-js" \
  -f runner/images/Dockerfile.base \
  -t qa-studio-runner:base runner/images
```

En Windows con WSL2 Ubuntu ya configurado (`.venv-linux` en `backend/`), puedes iniciar ambos servicios en `127.0.0.1` ejecutando `Iniciar_QA_Studio.bat` (usa rutas relativas al repositorio) y detenerlos con `Detener_QA_Studio.bat`.

## Pruebas y verificación

```bash
# Backend: linter + suite completa
cd backend
ruff check app tests
pytest -v

# Frontend: compilación de producción
cd frontend
npm run build
```
