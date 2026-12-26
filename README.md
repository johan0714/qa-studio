# QA Studio

Plataforma modular de auditoría, pruebas automatizadas y control de calidad de software con ejecución aislada de código de terceros.

---

## Estado real del producto y matriz de hitos

QA Studio se encuentra en **etapa de endurecimiento pre-producción (MVP + Etapa 2 + separación Control Plane / Data Plane)**. La siguiente tabla distingue con transparencia qué capacidades están operativas, cuáles son parciales o dependen de infraestructura externa, y cuáles permanecen pendientes:

| Hito / Módulo | Estado real | Alcance verificado y limitaciones honestas |
| --- | --- | --- |
| **Hito 0 — Base, Auth, RBAC, Bootstrap atómico y Bitácora** | **Implementado** | PostgreSQL 16 + Alembic (`projects.owner_id NOT NULL`), JWT, bootstrap atómico con `system_bootstrap_state`, registro público cerrado, gestión de usuarios desde UI, cifrado Fernet y bitácora sin secretos. |
| **Hito 1 — Proyectos, GitHub (solo lectura), Autodetección y Reglas** | **Implementado** | Alta/edición/eliminación de proyectos, resolución de ramas y descarga de repos públicos por URL, variables cifradas, reglas de negocio confirmables. Repositorios **privados** requieren configurar credenciales de GitHub App (`GITHUB_APP_ID`, clave privada). |
| **Hito 2 — Runner aislado, gVisor (`runsc`), Allowlist y TAR fail-closed** | **Implementado** | Servicio HTTP independiente (`runner/service/`), separado del backend, con sonda real de gVisor (`--runtime=runsc`), allowlist estricta de comandos y validación fail-closed de TAR (sin symlinks, dispositivos, path traversal ni bombas gzip). Requiere **host Linux con Docker + gVisor (`runsc`)** para ejecutar código real. |
| **Hitos 3–4 — Motor de auditoría F1–F11 y Evidencias SHA-256** | **Implementado** | F1–F4 planificación determinista (`PythonWebAdapter` y `NodeWebAdapter`), F5–F10 ejecución aislada (`pytest`, `bandit`, `playwright`, sonda staging en vivo, análisis estático/UX) y F11 consolidación. |
| **Hito 5 — Panel de seguimiento, logs, pausa y cancelación** | **Parcial** | La UI muestra métricas reales (sin porcentajes ficticios), registro de eventos, descarga de logs, pausa/reanudación y cancelación. El backend expone SSE (`/api/v1/audits/{id}/events/stream`), pero la UI actualmente actualiza mediante acciones/recarga manual (no suscrita a `EventSource` continuo). |
| **Hito 6 y Etapa 2 — Informes, PDF, Quality Gate e Historial** | **Implementado** | Dictamen determinista en servidor (`APPROVED`, `NOT_APPROVED`, `INCOMPLETE`), bloqueo de aprobaciones falsas (`allow_conditions=true` nunca devuelve `passed: true`), exportación PDF (ReportLab) y comparación de regresión entre auditorías. |
| **Hito 7 — Banco de validación del auditor (`validation_app/`)** | **Implementado** | 5 errores sembrados conocidos (`seeded_bugs.json`) con medición real de TP, FN y FP desde API y UI. |
| **Etapa 2 — Proveedor de IA (`AIProvider` + sanitizador + consentimiento)** | **Solo API** | Endpoints `/api/v1/ai/status`, `/api/v1/ai/consent`, `/api/v1/ai/consents` y sanitización de secretos implementados; desactivado por defecto (`AI_PROVIDER=disabled`) y sin pantalla UI dedicada. |
| **Posterior — Workers Celery + Redis** | **Parcial** | Tareas Celery (`backend/app/workers/tasks.py`) y servicio `worker` definidos en Compose; el flujo web de auditorías ejecuta hoy las peticiones HTTP directamente por defecto. |
| **Aislamiento multi-host (2 VMs) y CI gVisor self-hosted** | **Parcial (requiere infra)** | Manifiestos separados implementados (`docker-compose.control-plane.prod.yml` + `docker-compose.runner.prod.yml`), pero la terminación TLS/mTLS entre VMs y el runner self-hosted Linux con `runsc` en GitHub Actions dependen de la infraestructura de despliegue. |
| **Multiempresa / Organizaciones y más lenguajes** | **Pendiente** | El modelo de propiedad es por usuario propietario (`Project.owner_id`). Solo existen adaptadores para **Python** y **Node.js/TypeScript**. |

---

## Arquitectura de seguridad y separación de planos

Consulta el detalle completo en [`docs/security-model.md`](docs/security-model.md).

QA Studio separa estrictamente el **Plano de Control** del **Plano de Ejecución**:

- **Backend (`backend/`, FastAPI + SQLAlchemy 2.0 + Alembic + PostgreSQL 16):** autenticación, RBAC, proyectos, auditorías (F1–F11), hallazgos, evidencias SHA-256, informes PDF y Quality Gate. **Nunca invoca `docker` ni monta `/var/run/docker.sock`.**
- **Worker (`backend/`, Celery + Redis 7):** trabajos asíncronos opcionales. **Tampoco monta `/var/run/docker.sock`.**
- **Runner independiente (`runner/service/`, FastAPI):** único componente autorizado a invocar el daemon Docker para crear contenedores efímeros `--runtime=runsc` (gVisor) sin privilegios (`--user 65532:65532`, `--cap-drop ALL`, `--security-opt no-new-privileges:true`, `--read-only`, `--network none`, cuotas de CPU/RAM/PIDs/tmpfs, cero montajes del host).
- **Frontera real sobre `/var/run/docker.sock`:**
  - **Producción recomendada (2 VMs independientes):**
    - **Nodo A — Control Plane (`infra/docker-compose.control-plane.prod.yml`):** `postgres`, `redis`, `backend`, `worker` y `frontend`. **Cero `/var/run/docker.sock` en el servidor principal.**
    - **Nodo B — VM Linux desechable de ejecución (`infra/docker-compose.runner.prod.yml`):** únicamente `runner` + gVisor (`runsc`). **Sin PostgreSQL, sin Redis, sin `SECRET_KEY`, sin `FERNET_ENCRYPTION_KEY` ni credenciales de GitHub App.** Un compromiso del Runner no permite acceder a la base de datos ni al servidor principal.
  - **Staging / laboratorio en un solo host (`infra/docker-compose.prod.yml`):** conserva todos los servicios en un único host Docker para pruebas integradas controladas. **Limitación documentada:** compartir el mismo daemon Docker del host con `postgres` y `backend` no sustituye el aislamiento por VM cuando se ejecuta código de terceros no confiable.

---

## 1. Requisitos mínimos

### Servidor de producción (2 nodos recomendados)
- **Sistema operativo:** Linux x86_64/arm64 (Ubuntu 22.04/24.04 LTS o Debian 12) con kernel >= 5.15.
- **Nodo Control Plane:** 2–4 vCPU, 4–8 GB RAM, 40 GB SSD, Docker Engine >= 24.0 + Compose Plugin, proxy inverso con TLS.
- **Nodo Runner (VM dedicada desechable):** 4 vCPU, 8 GB RAM, 50 GB SSD, Docker Engine >= 24.0 + **gVisor (`runsc`)** registrado en `/etc/docker/daemon.json`, firewall restrictivo (entrada solo desde Nodo A vía TLS/mTLS; salida bloqueada a redes privadas y `169.254.169.254`).

### Entorno local de desarrollo
- **Python:** `>= 3.11` (CI ejecuta `3.12`).
- **Node.js:** **`>= 22.22.2`** (recomendado **`Node.js 24 LTS`**, requerido por `vitest 5` y `jsdom 31`).
- **Docker + gVisor (`runsc`)** en Linux o WSL2 Ubuntu para pruebas reales de sandbox.

---

## 2. Configuración de gVisor (`runsc`) e imagen sandbox (en el Nodo Runner)

```bash
# 1. Instalar y registrar runsc en Docker (revisar el script antes de ejecutarlo)
bash runner/scripts/setup-linux-gvisor.sh

# 2. Confirmar que runsc aparece registrado en Docker
docker info --format '{{json .Runtimes}}'

# 3. Construir la imagen base endurecida del sandbox (usuario 65532:65532)
docker build -f runner/images/Dockerfile.base -t qa-studio-runner:base runner/images
```

Para agregar paquetes específicos de un proyecto sin habilitar red saliente durante la auditoría:

```bash
docker build \
  --build-arg EXTRA_PIP_PACKAGES="paquete1 paquete2" \
  --build-arg EXTRA_NPM_PACKAGES="paquete-js" \
  -f runner/images/Dockerfile.base \
  -t qa-studio-runner:base runner/images
```

---

## 3. Instalación y variables de entorno

```bash
git clone https://github.com/johan0714/qa-studio.git
cd qa-studio
cp infra/env.example infra/.env.prod
chmod 600 infra/.env.prod
```

Genera secretos únicos (nunca los guardes en Git):

```bash
python3 -c "import secrets; print('SECRET_KEY=' + secrets.token_urlsafe(48))"
python3 -c "import secrets; print('RUNNER_API_TOKEN=' + secrets.token_urlsafe(48))"
python3 -c "import secrets; print('POSTGRES_PASSWORD=' + secrets.token_urlsafe(32))"
python3 -c "import secrets; print('REDIS_PASSWORD=' + secrets.token_urlsafe(32))"
python3 -c "from cryptography.fernet import Fernet; print('FERNET_ENCRYPTION_KEY=' + Fernet.generate_key().decode())"
```

### Variables críticas

| Variable | Servicio | Requisito / Nota |
| --- | --- | --- |
| `ENVIRONMENT` | Backend / Worker | `development`, `staging`, `production` o `test`. |
| `QA_RUNNER_ENV` | Runner | `development`, `staging`, `production` o `test`. **No usar `RUNNER_ENVIRONMENT`** (reservada por GitHub Actions con valores `github-hosted`/`self-hosted`). |
| `SECRET_KEY` | Backend / Worker | Secreto aleatorio `>= 32` caracteres (obligatorio en producción). |
| `FERNET_ENCRYPTION_KEY` | Backend / Worker | Clave Fernet válida (obligatoria en producción). |
| `RUNNER_URL` | Backend / Worker | URL HTTPS/red privada del Nodo Runner (ej. `https://runner.privado:8443`). |
| `RUNNER_API_TOKEN` | Backend, Worker y Runner | Secreto compartido `>= 32` caracteres; el Runner rechaza placeholders en `QA_RUNNER_ENV=production`. |
| `RUNNER_VERIFY_TLS` | Backend / Worker | `true` obligatorio en producción entre nodos separados. |
| `ALLOW_UNSANDBOXED_DEV_RUNNER` | Backend / Worker | `false` obligatorio (si es `true` en producción el backend aborta al arrancar). |
| `POSTGRES_USER/PASSWORD/DB` | Control Plane | Solo presentes en Nodo A (nunca en el Nodo Runner). |
| `REDIS_PASSWORD` | Control Plane | Solo presente en Nodo A (nunca en el Nodo Runner). |
| `CORS_ORIGINS` | Backend | Dominio HTTPS real del frontend (ej. `https://qa.tu-empresa.com`). |

---

## 4. Migraciones de base de datos (Nodo Control Plane)

Aplica las migraciones de Alembic antes de recibir tráfico:

```bash
docker compose --env-file infra/.env.prod -f infra/docker-compose.control-plane.prod.yml up -d postgres redis
docker compose --env-file infra/.env.prod -f infra/docker-compose.control-plane.prod.yml run --rm backend alembic upgrade head
```

### Recuperación administrativa de `projects.owner_id` (solo instalaciones heredadas)

La migración `d9b5c8e3a112` exige `projects.owner_id NOT NULL` y se detiene automáticamente si detecta registros heredados sin propietario:

```bash
docker compose --env-file infra/.env.prod -f infra/docker-compose.control-plane.prod.yml run --rm backend \
  python -m app.modules.auth.ownership_recovery --dry-run

docker compose --env-file infra/.env.prod -f infra/docker-compose.control-plane.prod.yml run --rm backend \
  python -m app.modules.auth.ownership_recovery --assign <PROJECT_UUID>=<correo-del-propietario>

docker compose --env-file infra/.env.prod -f infra/docker-compose.control-plane.prod.yml run --rm backend \
  alembic upgrade head
```

---

## 5. Inicialización controlada del administrador (Bootstrap atómico)

El registro público (`POST /api/v1/auth/register`) está permanentemente cerrado y nunca concede rol de administrador.

```bash
# Vía CLI seguro (sin exponer la contraseña en argumentos ni historial)
docker compose --env-file infra/.env.prod -f infra/docker-compose.control-plane.prod.yml run --rm -it backend \
  python -m app.modules.auth.bootstrap_admin \
  --email admin@tu-empresa.com \
  --full-name "Administrador QA"
```

Alternativa vía API (únicamente definiendo temporalmente `BOOTSTRAP_TOKEN` >= 24 caracteres y eliminándolo al terminar):

```bash
curl -X POST https://qa.tu-empresa.com/api/v1/auth/bootstrap \
  -H "Content-Type: application/json" \
  -H "X-Bootstrap-Token: $BOOTSTRAP_TOKEN" \
  -d '{"email":"admin@tu-empresa.com","full_name":"Administrador QA","password":"<contraseña-segura>"}'
```

Tras el bootstrap inicial, el administrador crea y gestiona nuevas cuentas desde la vista **Usuarios** (`POST /api/v1/auth/users`).

---

## 6. Despliegue

### A. Producción recomendada (2 VMs independientes)

```bash
# En VM B (Ejecución aislada con gVisor — solo `.env.runner` con QA_RUNNER_ENV y RUNNER_API_TOKEN)
docker compose --env-file infra/.env.runner -f infra/docker-compose.runner.prod.yml up -d --build

# En VM A (Control Plane — sin Docker socket)
docker compose --env-file infra/.env.prod -f infra/docker-compose.control-plane.prod.yml up -d --build
```

### B. Staging / laboratorio en un solo host

```bash
docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml up -d --build
docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml ps
```

---

## 7. Verificación real del Runner y gVisor

El endpoint de capacidad distingue explícitamente entre `runtime_detected`, `runtime_registered`, `runtime_tested` y `ready_for_production`. Solo devuelve `ready: true` tras lanzar un contenedor real con `--runtime=runsc`, confirmar `HostConfig.Runtime == "runsc"` y verificar su destrucción sin huérfanos:

```bash
curl -fsS http://127.0.0.1:8080/api/v1/system/status

# Suite real de integración gVisor (solo en host Linux con Docker + runsc)
cd runner
QA_REQUIRE_REAL_GVISOR=true pytest -v --no-cov -m gvisor_integration tests/test_gvisor_integration.py
```

---

## 8. Copias de seguridad y restauración

```bash
mkdir -p backups
TS=$(date +%Y%m%d_%H%M%S)

# Respaldo PostgreSQL + evidencias
docker compose --env-file infra/.env.prod -f infra/docker-compose.control-plane.prod.yml exec -T postgres \
  pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom > "backups/qa_studio_${TS}.dump"

docker run --rm \
  -v infra_qa_evidences_data:/data:ro \
  -v "$(pwd)/backups:/backups" \
  alpine tar czf "/backups/evidences_${TS}.tar.gz" -C /data .
```

Para restaurar: detén `backend` y `worker`, restaura el dump con `pg_restore --clean --if-exists`, extrae el tarball de evidencias, ejecuta `alembic upgrade head` y levanta nuevamente `backend` y `worker`.

---

## 9. Puesta en marcha local (Desarrollo)

```bash
# Terminal 1 — Runner aislado (Linux/WSL2 con Docker + gVisor)
export PYTHONPATH=.
export QA_RUNNER_ENV="development"
export RUNNER_API_TOKEN="dev-local-runner-token-at-least-32-chars"
uvicorn runner.service.app:app --host 127.0.0.1 --port 8090

# Terminal 2 — Backend Control Plane (sin acceso a Docker)
cd backend
export RUNNER_URL="http://127.0.0.1:8090"
export RUNNER_API_TOKEN="dev-local-runner-token-at-least-32-chars"
alembic upgrade head
uvicorn app.main:app --reload --host 127.0.0.1 --port 8010

# Terminal 3 — Frontend (Node.js >= 22.22.2 / Node 24 LTS)
cd frontend
npm ci
npm run dev
```

En Windows con WSL2 Ubuntu ya configurado (`backend/.venv-linux`), usa `Iniciar_QA_Studio.bat` para arrancar los 3 servicios sincronizados y `Detener_QA_Studio.bat` para detenerlos.

---

## 10. Pruebas, cobertura y seguridad en CI/CD

### Comandos de verificación local

```bash
# Frontend (Node.js >= 22.22.2 / Node 24 LTS)
cd frontend && npm ci && npm run lint && npm run typecheck && npm run test:coverage && npm audit --audit-level=high && npm run build

# Backend (Python 3.12)
cd backend && pip install -e ".[dev]" && ruff check app tests ../runner ../scripts && pytest -q
python scripts/check_coverage.py backend/coverage.xml --global-min 75 --module modules/auth=80 --module modules/sandbox=75 --module modules/reports=80
python scripts/check_pip_audit.py --ignore-file .pip-audit-ignore.json --output pip-audit-backend.json

# Runner (Python 3.12)
cd runner && pip install -e ".[dev]" && pytest -q -m "not gvisor_integration"
python scripts/check_coverage.py runner/coverage.xml --global-min 75 --module policy.py=85 --module command_policy.py=85 --module auth.py=85 --module redaction.py=85
python scripts/check_pip_audit.py -r runner/service/requirements.txt --ignore-file .pip-audit-ignore.json --output pip-audit-runner.json
```

### Política de cobertura y workflows activos

| Workflow | Qué verifica | Artefactos publicados | Umbrales bloqueantes |
| --- | --- | --- | --- |
| `frontend-ci.yml` | Node 24 LTS, ESLint, TypeScript, Vitest (`v8`), `npm audit --audit-level=high`, build | `frontend-coverage` (`lcov.info`, `coverage-summary.json`) | Lines/Funcs/Stmts `>= 70%`, Branches `>= 60%` |
| `backend-ci.yml` | Ruff, imports, migraciones Alembic en PostgreSQL 16, Bandit, `pip-audit`, Pytest | `backend-coverage`, `backend-pip-audit` | Global `>= 75%`; `auth >= 80%`, `sandbox >= 75%`, `reports >= 80%` |
| `runner-ci.yml` | Ruff, `pip-audit`, `pip install -e ".[dev]"`, Pytest unitario/seguridad, Dockerfiles, job opcional gVisor self-hosted | `runner-coverage`, `runner-pip-audit` | Global `>= 75%`; `policy/command_policy/auth/redaction >= 85%` |
| `integration-ci.yml` | PostgreSQL 16 + Redis 7 reales, `alembic upgrade head`, `test_services_integration.py` (PG, Redis, HTTP loopback Backend↔Runner), bootstrap, ownership, Quality Gate | `integration-coverage-and-audit` | Falla ante cualquier error de migración, servicio o prueba |
| `secrets-scan.yml` | Gitleaks sobre historial Git completo (push, PR, semanal) | — | Cualquier secreto detectado bloquea |
| `security.yml` | `pip-audit`, `npm audit`, Gitleaks y Trivy fs (`HIGH,CRITICAL`) en PR y semanal | `pip-audit-reports`, `npm-audit-report`, `trivy-fs-report` | Cualquier `HIGH`/`CRITICAL` sin excepción vigente bloquea |

### Excepciones auditadas de falsos positivos
- **`pip-audit` (`.pip-audit-ignore.json`):** requiere `id`, `package`, `justification`, `owner` y `expires_on` (`YYYY-MM-DD`). `scripts/check_pip_audit.py` falla automáticamente si una excepción expira.
- **`Trivy` (`.trivyignore`):** cada entrada debe ir precedida por comentarios `# Justificación:`, `# Responsable:` y `# Revisar / expira: YYYY-MM-DD`.
- **`Gitleaks` (`.gitleaks.toml`):** únicamente para placeholders ficticios en plantillas o fixtures de prueba; nunca para credenciales reales.

---

## 11. Solución de problemas

| Síntoma | Causa probable | Acción correctiva |
| --- | --- | --- |
| `ValidationError` en `QA_RUNNER_ENV` | Valor fuera de `development`, `staging`, `production`, `test` | Corrige `QA_RUNNER_ENV` (nunca mezcles la variable de CI `RUNNER_ENVIRONMENT`). |
| Vitest falla o reporta `0%` de cobertura | Versión de Node.js `< 22.22.2` (ej. Node 20) | Usa `Node.js 24 LTS` (o `>= 22.22.2`). |
| `sandbox.ready_for_production: false` con `runtime_registered: false` | `runsc` no está registrado en `/etc/docker/daemon.json` | Ejecuta `runner/scripts/setup-linux-gvisor.sh`, reinicia `dockerd` y revisa `docker info`. |
| `sandbox.ready_for_production: false` con `runtime_tested: false` | Falta la imagen `qa-studio-runner:base` o falla el contenedor de sonda | Construye `qa-studio-runner:base` y revisa `reason` en `/api/v1/system/status`. |
| `HTTP 503` en `/v1/capability` o `/api/v1/auth/bootstrap` | Falta `RUNNER_API_TOKEN` o `BOOTSTRAP_TOKEN` | Configura los secretos en `.env.prod` o usa el CLI `bootstrap_admin`. |
| Quality Gate devuelve `INCOMPLETE` o `NOT_APPROVED` | Faltan pruebas ejecutadas, hubo error de infra o hay hallazgos altos/críticos | `allow_conditions=true` nunca aprueba el gate; resuelve los hallazgos y completa las pruebas reales. |
