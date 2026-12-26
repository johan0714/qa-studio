# Modelo de Seguridad y Aislamiento — QA Studio (Sección 13)

## 1. Separación de planos (Control Plane vs Data Plane)

- **Control Plane (`backend/` + `worker`):** FastAPI, Celery, PostgreSQL 16, Redis 7, credenciales de GitHub App, evidencias y secretos cifrados con Fernet. **Nunca** invoca `docker`, nunca ejecuta código de terceros y nunca monta `/var/run/docker.sock`.
- **Data Plane (`runner/service/`):** servicio HTTP autenticado independiente (`Bearer RUNNER_API_TOKEN` con `hmac.compare_digest`), único componente autorizado a invocar el daemon Docker para lanzar contenedores efímeros bajo **gVisor (`runsc`)** (o microVM Firecracker/Kata).
- **Separación de variables de entorno:** el entorno de aplicación del runner usa `QA_RUNNER_ENV` (`development`, `staging`, `production`, `test`) para no colisionar con la variable reservada de infraestructura `RUNNER_ENVIRONMENT` de GitHub Actions (`github-hosted` / `self-hosted`).

---

## 2. Revisión arquitectónica de `/var/run/docker.sock` y frontera real de aislamiento

### Limitación del despliegue en un solo host (`infra/docker-compose.prod.yml`)
Montar `/var/run/docker.sock` en el servicio `runner` **dentro del mismo host Docker** donde corren `postgres`, `redis` y `backend` **no establece una frontera de seguridad absoluta**:
- Separar redes Docker (`internal_net` vs `runner_net`) bloquea el tráfico de red directo entre contenedores, pero **un proceso comprometido dentro del contenedor `runner` con acceso al daemon Docker del mismo host podría crear un contenedor privilegiado o inspeccionar/entrar en `postgres` y `backend`**.
- Por lo tanto, `infra/docker-compose.prod.yml` está clasificado explícitamente como **topología de staging o laboratorio de un solo host**, no como aislamiento total para repositorios de terceros no confiables.

### Arquitectura de producción en dos VMs independientes (obligatoria para código no confiable)
Para garantizar que un compromiso del `runner` **no permita acceder a PostgreSQL, Redis, secretos ni al servidor principal**, el repositorio provee dos manifiestos separados:

1. **Nodo A — VM Control Plane (`infra/docker-compose.control-plane.prod.yml`):**
   - Ejecuta `postgres`, `redis`, `backend`, `worker` y `frontend`.
   - **Cero acceso a `/var/run/docker.sock`** en todos los servicios del nodo.
   - Se comunica con el Nodo B mediante `RUNNER_URL` (HTTPS/mTLS o red privada/WireGuard) y `RUNNER_API_TOKEN`.
2. **Nodo B — VM Linux desechable de ejecución (`infra/docker-compose.runner.prod.yml`):**
   - Ejecuta exclusivamente `runner` + Docker Engine + gVisor (`runsc`).
   - **Sin PostgreSQL, sin Redis, sin Backend y sin secretos de aplicación (`SECRET_KEY`, `FERNET_ENCRYPTION_KEY`, `GITHUB_APP_*`).**
   - Firewall de red/VPC: solo acepta tráfico entrante hacia el Runner desde la IP privada del Nodo A (detrás de TLS/mTLS) y bloquea toda salida hacia redes internas y metadata cloud (`169.254.169.254`).
   - El contenedor `runner` corre con `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true` y límites de CPU/RAM.

---

## 3. Controles obligatorios validados en cada sandbox efímero

Validados tanto en el Control Plane (`backend/app/modules/sandbox/policy.py`) como de forma independiente en el Data Plane (`runner/service/policy.py` y `runner/service/docker_runtime.py`):

- **Aislamiento de kernel:** `--runtime=runsc` (gVisor) verificado con sonda real (creación, ejecución efectiva, comprobación de `HostConfig.Runtime == "runsc"` y destrucción sin huérfanos). Nunca se considera listo solo por existir el binario `runsc`.
- **Sin privilegios:** `--user 65532:65532`, `privileged=False`, `--cap-drop ALL`, `--security-opt no-new-privileges:true`.
- **Sistema de archivos:** raíz de solo lectura (`--read-only`), `tmpfs` acotados y sin `suid` para `/tmp` (`noexec,nosuid`) y `/workspace` (`nosuid`), **cero montajes del host**.
- **Cuotas de recursos:** CPU (`0 < cpu <= 8`), memoria y `--memory-swap` iguales (`128..16384 MB`), `--pids-limit` (`16..2048`), disco `tmpfs` (`64..4096 MB`), timeout (`10..3600 s`) y límite de concurrencia de sandboxes (`RUNNER_MAX_CONCURRENT_SANDBOXES`).
- **Red saliente:** `--network none` por defecto; bloqueo estricto de CIDRs internos (`127.0.0.0/8`, `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`) y metadata cloud (`169.254.0.0/16`).
- **Limpieza garantizada:** los contenedores efímeros se destruyen con `docker rm -f` al finalizar, ante errores de creación/carga, ante cancelación (`cancel_job`) y al apagar el servicio (`cleanup_all`).

---

## 4. Políticas de comandos y carga segura de workspaces (`tar`)

- **Allowlist estricta de comandos (`runner/service/command_policy.py`):** solo se permiten `pytest` (flags seguros, sin metacaracteres de shell ni rutas fuera del workspace), `bandit -r . -q`, `npx [--no-install] playwright test` (flags acotados) y la sonda interna controlada `live_probe`. Cualquier comando arbitrario (`sh`, `bash`, `python -c`, `curl`, etc.) es rechazado con HTTP 400.
- **Validación fail-closed de archivos TAR (`runner/service/docker_runtime.py`):** rechaza con HTTP 400 archivos vacíos/corruptos, rutas absolutas POSIX/Windows (`/` o `C:/`), path traversal (`..`), backslashes (`\`), enlaces simbólicos (`SYMTYPE`), hardlinks (`LNKTYPE`), dispositivos especiales (`CHRTYPE`/`BLKTYPE`), FIFOs, exceso de archivos (`> 10000`) y bombas de compresión (límite comprimido `max_bytes` y descomprimido `max_bytes * 4` leído por flujo acotado). Además, la extracción dentro del sandbox usa `tarfile.extractall('/workspace', filter='data')`.

---

## 5. Comportamiento fail-closed y protección de secretos

- Si el servicio Runner no está configurado, no responde o no supera la verificación real de gVisor, el sistema **bloquea toda ejecución de código de terceros** (`ready_for_production: false`, `SandboxUnavailableError` / HTTP 503). En producción `ALLOW_UNSANDBOXED_DEV_RUNNER=true` impide el arranque del backend.
- Variables de proyecto cifradas con Fernet en PostgreSQL; `platform_audit_logs` nunca almacena contraseñas, JWTs ni tokens.
- Tanto el Runner (`redact_runner_output`) como el cliente HTTP del Backend (`RemoteRunnerSandboxManager._redact`) redactan `RUNNER_API_TOKEN`, tokens GitHub, JWT/Bearer, contraseñas en URLs y secretos del proyecto en salidas y mensajes de error.
- Acceso a GitHub exclusivamente en **solo lectura**; QA Studio nunca modifica el repositorio auditado.

---

## 6. Riesgos residuales documentados

1. **Topología de un solo host (`infra/docker-compose.prod.yml`):** mantener únicamente para staging o pruebas internas; en producción real usar la separación en dos VMs (`docker-compose.control-plane.prod.yml` + `docker-compose.runner.prod.yml`).
2. **Cifrado de transporte Backend ↔ Runner:** la terminación TLS/mTLS entre el Nodo A y el Nodo B debe configurarse en el proxy inverso o túnel privado (WireGuard/mTLS) con `RUNNER_VERIFY_TLS=true`.
3. **Pruebas reales de gVisor en CI:** los runners hospedados por GitHub (`ubuntu-latest`) no incluyen `runsc`; la verificación real en CI requiere habilitar un runner self-hosted Linux con gVisor (`vars.ENABLE_GVISOR_SELF_HOSTED_CI=true`).
