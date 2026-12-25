# Modelo de Seguridad y Aislamiento — QA Studio (Sección 13)

## 1. Separación de planos
- **Control Plane** (`backend/`): FastAPI, PostgreSQL, Redis, credenciales de GitHub App y variables cifradas. **Nunca** ejecuta código de terceros ni monta `/var/run/docker.sock`.
- **Data Plane** (`runner/`): nodo Linux desechable que ejecuta código del repositorio auditado dentro de **gVisor (`runsc`)** o microVM (**Firecracker / Kata**).

## 2. Controles obligatorios validados en código
En `backend/app/modules/sandbox/policy.py`:
- Usuario no-root (`65532:65532`).
- `privileged=False`, `cap_drop=ALL`, `no-new-privileges:true`.
- Sistema de archivos raíz de solo lectura (`--read-only`) con `tmpfs` acotado para `/tmp` y `/workspace`.
- Montajes prohibidos: `docker.sock`, `/var/run/docker`, `/run/containerd`, `/proc/kcore`, `/etc/shadow`.
- Cuotas obligatorias: CPU (`0 < cpu <= 8`), memoria (`128..16384 MB`), PIDs (`16..2048`), timeout (`10..3600 s`).
- Red saliente denegada por defecto (`none`) y bloqueo estricto de CIDRs internos y metadata cloud (`169.254.169.254`).

## 3. Comportamiento fail-closed
Cuando QA Studio se ejecuta en un host sin Linux + runtime reforzado (por ejemplo, esta máquina Windows de desarrollo sin Docker ni WSL), `FailClosedSandboxManager` **rechaza ejecutar código de terceros** con `SandboxUnavailableError` en lugar de degradar silenciosamente a ejecución directa en el host.

## 4. Protección de secretos y evidencias
- Variables de entorno cifradas con Fernet en PostgreSQL; los secretos nunca se registran en `platform_audit_logs`.
- `redact_secrets()` limpia tokens de GitHub, API keys, JWT/Bearer, contraseñas en URLs y valores explícitos antes de persistir logs o evidencias.
- Acceso a GitHub exclusivamente en **solo lectura**; QA Studio nunca modifica el repositorio original.
