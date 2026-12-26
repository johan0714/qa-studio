# QA Studio

Plataforma modular de auditoría, pruebas automatizadas y control de calidad de software con ejecución aislada de código de terceros.

## Arquitectura real

QA Studio separa estrictamente el **Plano de Control** del **Plano de Ejecución**:

- **Backend (`backend/`, FastAPI + SQLAlchemy 2.0 + Alembic + PostgreSQL 16):** autenticación JWT, RBAC, proyectos, auditorías (F1–F11), hallazgos, evidencias con SHA-256, informes PDF y Quality Gate por entorno. **Nunca invoca Docker ni monta `/var/run/docker.sock`.**
- **Worker (`backend/`, Celery + Redis 7):** trabajos prolongados y tareas asíncronas. **Tampoco monta `/var/run/docker.sock`.**
- **Runner independiente (`runner/service/`, FastAPI):** único servicio autorizado a comunicarse con el daemon Docker para crear, cargar por `tar` sanitizado, ejecutar comandos en allowlist (`pytest`, `bandit -r . -q`, `npx playwright test`, `live_probe`), consultar, cancelar y destruir contenedores efímeros bajo `--runtime=runsc` (gVisor). Aislado en la red interna `runner_net` sin acceso a PostgreSQL, Redis ni volúmenes de evidencias.
- **Frontend (`frontend/`, React + TypeScript + Vite + Tailwind CSS + Nginx sin privilegios):** interfaz de operación y proxy `/api/`.
- **Banco de validación (`validation_app/`):** aplicación con 5 errores sembrados conocidos (`seeded_bugs.json`) para medir el motor real (TP, FN, FP).
- **CI/CD (`.github/workflows/`):** workflows activos para Backend (`backend-ci.yml`), Frontend (`frontend-ci.yml`), Runner (`runner-ci.yml`) e Integración (`integration-ci.yml`).

---

## 1. Requisitos mínimos del servidor (Producción)

- **Sistema operativo:** Linux x86_64/arm64 (Ubuntu 22.04/24.04 LTS o Debian 12) con kernel >= 5.15.
- **Recursos mínimos:** 4 vCPU, 8 GB RAM, 50 GB SSD (ajustar según `RUNNER_MAX_CONCURRENT_SANDBOXES`).
- **Software base en el host:**
  - Docker Engine >= 24.0 + Docker Compose Plugin (`docker compose version`).
  - **gVisor (`runsc`)** instalado y registrado como runtime en `/etc/docker/daemon.json`.
  - Proxy inverso con TLS (Nginx/Caddy/Traefik) frente al puerto local expuesto por `frontend` (`127.0.0.1:8080`).

---

## 2. Configuración de gVisor (`runsc`) e imagen sandbox

Antes de arrancar producción, instala gVisor en el servidor Linux y construye la imagen base de ejecución:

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

## 3. Instalación y configuración de variables

```bash
git clone https://github.com/johan0714/qa-studio.git
cd qa-studio
cp infra/env.example infra/.env.prod
chmod 600 infra/.env.prod
```

Genera secretos únicos (nunca los guardes en Git):

```bash
# SECRET_KEY y RUNNER_API_TOKEN (>= 32 caracteres aleatorios, distintos entre sí)
python3 -c "import secrets; print('SECRET_KEY=' + secrets.token_urlsafe(48))"
python3 -c "import secrets; print('RUNNER_API_TOKEN=' + secrets.token_urlsafe(48))"
python3 -c "import secrets; print('POSTGRES_PASSWORD=' + secrets.token_urlsafe(32))"
python3 -c "import secrets; print('REDIS_PASSWORD=' + secrets.token_urlsafe(32))"

# FERNET_ENCRYPTION_KEY (clave Fernet válida de 32 bytes base64)
python3 -c "from cryptography.fernet import Fernet; print('FERNET_ENCRYPTION_KEY=' + Fernet.generate_key().decode())"
```

Edita `infra/.env.prod` y define al menos:
- `ENVIRONMENT=production`
- `SECRET_KEY`, `FERNET_ENCRYPTION_KEY`
- `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`
- `REDIS_PASSWORD`
- `RUNNER_API_TOKEN` (compartido exclusivamente entre `backend`/`worker` y `runner`)
- `CORS_ORIGINS` (dominio HTTPS real del frontend, por ejemplo `https://qa.tu-empresa.com`)
- `ALLOW_UNSANDBOXED_DEV_RUNNER=false` (obligatorio en producción)

---

## 4. Migraciones de base de datos

Aplica las migraciones de Alembic antes de recibir tráfico:

```bash
docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml up -d postgres redis
docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml run --rm backend alembic upgrade head
```

### Recuperación administrativa de `projects.owner_id` (solo instalaciones heredadas)

La migración `d9b5c8e3a112` exige `projects.owner_id NOT NULL` y se detiene automáticamente si detecta registros heredados sin propietario (nunca los reasigna ciegamente). Si actualizas una base antigua con filas `NULL`:

```bash
# 1. Inspeccionar proyectos sin propietario y evidencia auditable disponible
docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml run --rm backend \
  python -m app.modules.auth.ownership_recovery --dry-run

# 2. Recuperar por evidencia y asignar explícitamente proyectos indeterminados
docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml run --rm backend \
  python -m app.modules.auth.ownership_recovery \
  --assign <PROJECT_UUID>=<correo-del-propietario>

# 3. Reaplicar la migración NOT NULL
docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml run --rm backend alembic upgrade head
```

---

## 5. Inicialización controlada del administrador (Bootstrap atómico)

El registro público (`POST /api/v1/auth/register`) está permanentemente deshabilitado y nunca otorga privilegios de administrador.

Inicializa el único administrador inicial por CLI seguro (sin exponer la contraseña en argumentos ni en el repositorio):

```bash
docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml run --rm -it backend \
  python -m app.modules.auth.bootstrap_admin \
  --email admin@tu-empresa.com \
  --full-name "Administrador QA"
```

Alternativa vía API (únicamente si definiste temporalmente `BOOTSTRAP_TOKEN` >= 24 caracteres):

```bash
curl -X POST https://qa.tu-empresa.com/api/v1/auth/bootstrap \
  -H "Content-Type: application/json" \
  -H "X-Bootstrap-Token: $BOOTSTRAP_TOKEN" \
  -d '{"email":"admin@tu-empresa.com","full_name":"Administrador QA","password":"<contraseña-segura>"}'
```

Tras completar el bootstrap, elimina `BOOTSTRAP_TOKEN` de `infra/.env.prod`. El estado queda sellado atómicamente en la tabla `system_bootstrap_state` (restricción `UNIQUE`) y persiste tras reinicios. Las cuentas adicionales se crean desde la pantalla **Usuarios** (`POST /api/v1/auth/users`).

---

## 6. Arranque en producción

```bash
# Construir e iniciar todos los servicios (postgres, redis, runner, backend, worker, frontend)
docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml up -d --build

# Comprobar estado y health checks
docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml ps
```

---

## 7. Verificación real del Runner y gVisor

El endpoint de capacidad distingue explícitamente entre `runtime_detected`, `runtime_registered`, `runtime_tested` y `ready_for_production`. Solo devuelve `ready: true` tras lanzar un contenedor real con `--runtime=runsc`, comprobar `HostConfig.Runtime == "runsc"` y verificar su eliminación sin huérfanos:

```bash
# Verificar estado reportado por el backend (Control Plane -> Runner)
curl -fsS http://127.0.0.1:8080/api/v1/system/status

# Ejecutar la suite real de integración gVisor (12 escenarios) sobre el host Linux
PYTHONPATH=. QA_REQUIRE_REAL_GVISOR=true pytest -v -m gvisor_integration runner/tests/test_gvisor_integration.py
```

---

## 8. Copias de seguridad (Backups)

Respalda conjuntamente PostgreSQL y el volumen de evidencias (`qa_evidences_data`):

```bash
mkdir -p backups
TS=$(date +%Y%m%d_%H%M%S)

# 1. Respaldo lógico consistente de PostgreSQL
docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml exec -T postgres \
  pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom > "backups/qa_studio_${TS}.dump"

# 2. Respaldo comprimido del volumen de evidencias y PDFs
docker run --rm \
  -v infra_qa_evidences_data:/data:ro \
  -v "$(pwd)/backups:/backups" \
  alpine tar czf "/backups/evidences_${TS}.tar.gz" -C /data .
```

---

## 9. Restauración

```bash
# 1. Detener backend y worker para evitar escrituras durante la restauración
docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml stop backend worker

# 2. Restaurar PostgreSQL
docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml exec -T postgres \
  pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists < backups/qa_studio_YYYYMMDD_HHMMSS.dump

# 3. Restaurar volumen de evidencias
docker run --rm \
  -v infra_qa_evidences_data:/data \
  -v "$(pwd)/backups:/backups:ro" \
  alpine sh -c "rm -rf /data/* && tar xzf /backups/evidences_YYYYMMDD_HHMMSS.tar.gz -C /data"

# 4. Verificar migraciones y levantar servicios
docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml run --rm backend alembic upgrade head
docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml up -d backend worker
```

---

## 10. Actualización de versiones

1. Crea una copia de seguridad completa (sección 8).
2. Descarga la nueva versión y reconstruye las imágenes:
   ```bash
   git fetch origin && git checkout <tag-o-rama>
   docker build -f runner/images/Dockerfile.base -t qa-studio-runner:base runner/images
   docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml build
   ```
3. Aplica migraciones antes de arrancar el nuevo código:
   ```bash
   docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml run --rm backend alembic upgrade head
   ```
4. Reinicia los servicios y verifica `/api/v1/health` y `/api/v1/system/status`:
   ```bash
   docker compose --env-file infra/.env.prod -f infra/docker-compose.prod.yml up -d
   ```

---

## 11. Puesta en marcha local (Desarrollo)

### Arranque manual separado (3 procesos: Runner + Backend + Frontend)

```bash
# Terminal 1 — Runner aislado (Linux/WSL2 con Docker + gVisor)
export PYTHONPATH=.
export RUNNER_API_TOKEN="dev-local-runner-token-at-least-32-chars"
uvicorn runner.service.app:app --host 127.0.0.1 --port 8090

# Terminal 2 — Backend Control Plane (sin acceso a Docker)
cd backend
export RUNNER_URL="http://127.0.0.1:8090"
export RUNNER_API_TOKEN="dev-local-runner-token-at-least-32-chars"
alembic upgrade head
uvicorn app.main:app --reload --host 127.0.0.1 --port 8010

# Terminal 3 — Frontend (Node.js 20+)
cd frontend
npm install
npm run dev
```

En Windows con WSL2 Ubuntu ya configurado (`backend/.venv-linux`), puedes iniciar los tres servicios en `127.0.0.1` mediante `Iniciar_QA_Studio.bat` y detenerlos con `Detener_QA_Studio.bat`.

---

## 12. Pruebas, cobertura y seguridad en CI/CD

### Comandos de verificación local

```bash
# Backend: lint, cobertura con umbral global >= 75% y módulos críticos
cd backend
ruff check app tests ../runner ../scripts
pytest -v
python ../scripts/check_coverage.py coverage.xml \
  --global-min 75 --module modules/auth=80 --module modules/sandbox=75 --module modules/reports=80
python ../scripts/check_pip_audit.py --ignore-file ../.pip-audit-ignore.json --output pip-audit-backend.json

# Runner: pruebas unitarias/API con cobertura >= 75% y políticas críticas >= 85%
cd runner
pytest -v -m "not gvisor_integration"
python ../scripts/check_coverage.py coverage.xml \
  --global-min 75 --module policy.py=85 --module command_policy.py=85 --module auth.py=85 --module redaction.py=85
python ../scripts/check_pip_audit.py -r service/requirements.txt --ignore-file ../.pip-audit-ignore.json --output pip-audit-runner.json

# Runner: pruebas reales contra Docker + gVisor (solo en host Linux/WSL2 con runsc)
cd runner
QA_REQUIRE_REAL_GVISOR=true pytest -v --no-cov -m gvisor_integration tests/test_gvisor_integration.py

# Frontend: ESLint, TypeScript, Vitest con umbrales (70/70/60/70), npm audit y build
cd frontend
npm run lint
npm run typecheck
npm run test:coverage
npm audit --audit-level=high
npm run build
```

### Política de cobertura (unitaria e integración)

- **Frontend (`frontend/vitest.config.ts`):** proveedor `v8`, reportes `text`, `lcov` y `json-summary`; umbrales bloqueantes en CI: `lines >= 70%`, `functions >= 70%`, `branches >= 60%`, `statements >= 70%`. Artefacto publicado: `frontend-coverage-report`.
- **Backend (`backend/pyproject.toml`):** `pytest-cov` con `branch = true`, umbral global `>= 75%`, más verificación granular en `scripts/check_coverage.py` para módulos críticos (`modules/auth >= 80%`, `modules/sandbox >= 75%`, `modules/reports >= 80%`). Artefactos: `coverage.xml` y `htmlcov/`.
- **Runner (`runner/pyproject.toml`):** `pytest-cov` con `branch = true`, umbral global `>= 75%`, y módulos de seguridad críticos (`policy.py`, `command_policy.py`, `auth.py`, `redaction.py`) `>= 85%`.
- **Integración (`integration-ci.yml`):** mide cobertura de la suite de seguridad e integración en un artefacto separado (`coverage-integration.xml`, `htmlcov-integration/` y `.coverage`) con `--cov-fail-under=0` porque ejecuta un subconjunto focalizado (no toda la suite). Para consolidar localmente cobertura unitaria + integración usa:
  ```bash
  cd backend
  COVERAGE_FILE=.coverage.unit pytest -q --cov=app
  COVERAGE_FILE=.coverage.int pytest -q --cov=app --cov-fail-under=0 tests/test_admin_bootstrap.py tests/test_ownership_isolation.py
  coverage combine .coverage.unit .coverage.int
  coverage report && coverage xml -o coverage-combined.xml
  ```

### Controles de cadena de suministro, secretos y excepciones auditadas

| Control | Workflow | Frecuencia / Disparo | Criterio de bloqueo |
| --- | --- | --- | --- |
| `pip-audit` (`backend` y `runner`) | `backend-ci.yml`, `runner-ci.yml`, `integration-ci.yml`, `security.yml` | Push, PR, semanal (lunes 05:00 UTC) | Falla ante vulnerabilidades conocidas sin excepción vigente o ante excepciones expiradas. |
| `npm audit --audit-level=high` | `frontend-ci.yml`, `security.yml` | Push, PR, semanal | Falla ante vulnerabilidades `HIGH` o `CRITICAL`. |
| `Gitleaks` (`.gitleaks.toml`) | `secrets-scan.yml`, `security.yml` | Push, PR, semanal (lunes 04:00 UTC) | Falla ante cualquier secreto/credencial detectado en el historial Git. |
| `Trivy fs` (`.trivyignore`) | `security.yml` | PR, semanal (lunes 05:00 UTC) | Falla ante vulnerabilidades o malas configuraciones IaC/Docker `HIGH`/`CRITICAL`. |
| `Dependabot` (`.github/dependabot.yml`) | GitHub nativo | Semanal (lunes 06:00 UTC) | Abre PRs agrupados (minor/patch) para `pip` (`backend/`, `runner/service/`), `npm` (`frontend/`) y `github-actions`. |

**Cómo interpretar fallos y excepcionar falsos positivos de forma auditada:**
1. **Prioridad siempre:** actualizar la dependencia afectada o corregir la mala configuración reportada.
2. **Excepción auditada en `pip-audit` (`.pip-audit-ignore.json`):** únicamente si el CVE no aplica al vector de uso o no existe parche todavía, añadir un objeto en `"exemptions"` con `id`, `package`, `justification`, `owner` y `expires_on` (`YYYY-MM-DD`, máximo 30–60 días). `scripts/check_pip_audit.py` **falla automáticamente** si falta justificación o si la fecha expiró.
3. **Excepción auditada en `Trivy` (`.trivyignore`):** registrar el identificador del hallazgo precedido por comentarios obligatorios con `# Justificación:`, `# Responsable:` y `# Revisar / expira: YYYY-MM-DD`.
4. **Excepción en `Gitleaks` (`.gitleaks.toml`):** solo para placeholders ficticios en plantillas o fixtures de prueba; nunca excepcionar secretos reales (si un secreto real se filtró, rotarlo inmediatamente y purgar el historial).

---

## 13. Solución de problemas

| Síntoma | Causa probable | Acción correctiva |
| --- | --- | --- |
| `sandbox.ready_for_production: false` con `runtime_registered: false` | `runsc` no está registrado en `/etc/docker/daemon.json` | Ejecuta `runner/scripts/setup-linux-gvisor.sh`, reinicia `dockerd` y comprueba `docker info --format '{{json .Runtimes}}'`. |
| `sandbox.ready_for_production: false` con `runtime_tested: false` | Falta la imagen `qa-studio-runner:base` o `runsc` falla al crear el contenedor | Ejecuta `docker build -f runner/images/Dockerfile.base -t qa-studio-runner:base runner/images` y revisa `reason` en `/api/v1/sandbox/policy?force_refresh=true`. |
| `HTTP 503` al consultar `/v1/capability` o `/api/v1/auth/bootstrap` | Falta `RUNNER_API_TOKEN` o `BOOTSTRAP_TOKEN` (< 24/32 caracteres) | Configura los secretos en `.env.prod` o usa el CLI `python -m app.modules.auth.bootstrap_admin`. |
| `HTTP 409` en bootstrap inicial | Ya existe un administrador registrado en BD | Inicia sesión con el administrador existente o crea nuevos usuarios desde **Usuarios** (`POST /api/v1/auth/users`). |
| `alembic upgrade head` falla en `d9b5c8e3a112` | Existen proyectos heredados con `owner_id IS NULL` | Ejecuta `python -m app.modules.auth.ownership_recovery --dry-run` y asigna los proyectos pendientes explícitamente con `--assign`. |
| Quality Gate devuelve `INCOMPLETE` o `NOT_APPROVED` | Pruebas obligatorias sin ejecutar, errores de infraestructura, hallazgos altos/críticos o condiciones abiertas | El parámetro `allow_conditions=true` nunca aprueba el gate; corrige los hallazgos o completa la ejecución real de pruebas antes de publicar. |
