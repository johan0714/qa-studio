@echo off
chcp 65001 >nul
title QA Studio - Iniciador

set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"
set "BACKEND_DIR=%ROOT_DIR%\backend"
set "FRONTEND_DIR=%ROOT_DIR%\frontend"

rem Genera un token efímero local por sesión para autenticar Backend <-> Runner (nunca hardcodeado en Git)
for /f "delims=" %%T in ('powershell -NoProfile -Command "[Convert]::ToBase64String((1..32 | ForEach-Object { Get-Random -Minimum 0 -Maximum 256 })) -replace '[^A-Za-z0-9]','A'"') do set "QA_LOCAL_RUNNER_TOKEN=%%T"

echo ====================================================================
echo   QA STUDIO — Iniciando servicios separados (Runner + Backend + UI)
echo ====================================================================
echo.

powershell -NoProfile -Command "if ((Test-NetConnection -ComputerName 127.0.0.1 -Port 8090 -WarningAction SilentlyContinue).TcpTestSucceeded) { exit 0 } else { exit 1 }"
if %errorlevel%==0 (
    echo [OK] Runner aislado ya esta activo en http://127.0.0.1:8090
) else (
    echo [1/3] Arrancando Runner aislado independiente en Ubuntu (WSL2 + gVisor, 127.0.0.1:8090)...
    start "QA Studio - Runner Aislado (gVisor 8090)" /D "%ROOT_DIR%" wsl.exe -d Ubuntu --cd "%ROOT_DIR%" -- bash -c "source backend/.venv-linux/bin/activate && export PYTHONPATH=. && export RUNNER_API_TOKEN='%QA_LOCAL_RUNNER_TOKEN%' && uvicorn runner.service.app:app --host 127.0.0.1 --port 8090; echo ''; read -p 'Runner detenido. Presiona Enter para cerrar...'"
)

powershell -NoProfile -Command "if ((Test-NetConnection -ComputerName 127.0.0.1 -Port 8010 -WarningAction SilentlyContinue).TcpTestSucceeded) { exit 0 } else { exit 1 }"
if %errorlevel%==0 (
    echo [OK] Backend ya esta activo en http://127.0.0.1:8010
) else (
    echo [2/3] Aplicando migraciones y arrancando Backend Control Plane (sin Docker, 127.0.0.1:8010)...
    start "QA Studio - Backend Control Plane (8010)" /D "%BACKEND_DIR%" wsl.exe -d Ubuntu --cd "%BACKEND_DIR%" -- bash -c "source .venv-linux/bin/activate && export RUNNER_URL='http://127.0.0.1:8090' && export RUNNER_API_TOKEN='%QA_LOCAL_RUNNER_TOKEN%' && alembic upgrade head && uvicorn app.main:app --reload --host 127.0.0.1 --port 8010; echo ''; read -p 'Backend detenido. Presiona Enter para cerrar...'"
)

powershell -NoProfile -Command "if ((Test-NetConnection -ComputerName 127.0.0.1 -Port 5199 -WarningAction SilentlyContinue).TcpTestSucceeded) { exit 0 } else { exit 1 }"
if %errorlevel%==0 (
    echo [OK] Frontend ya esta activo en http://127.0.0.1:5199
) else (
    echo [3/3] Iniciando Frontend en 127.0.0.1:5199...
    start "QA Studio - Frontend (Vite 5199)" /D "%FRONTEND_DIR%" cmd /k npm.cmd run dev
)

echo.
echo Esperando a que Runner, Backend y Frontend respondan...
powershell -NoProfile -Command "$ready=$false; for($i=0; $i -lt 35; $i++){ try { $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:8090/health; $h = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:8010/api/v1/health; $f = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:5199/; if($r.StatusCode -eq 200 -and $h.StatusCode -eq 200 -and $f.StatusCode -eq 200){ $ready=$true; break } } catch {}; Start-Sleep -Seconds 1 }; if($ready){ Write-Host '[LISTO] QA Studio operativo en http://127.0.0.1:5199/' -ForegroundColor Green } else { Write-Host '[AVISO] Los servicios siguen iniciando; revisa las ventanas abiertas.' -ForegroundColor Yellow }"

start "" "http://127.0.0.1:5199/"
echo.
echo Puedes cerrar esta ventana del iniciador (deja abiertas las ventanas de Runner, Backend y Frontend).
timeout /t 4 >nul
