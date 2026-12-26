@echo off
chcp 65001 >nul
title QA Studio - Iniciador

set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"
set "BACKEND_DIR=%ROOT_DIR%\backend"
set "FRONTEND_DIR=%ROOT_DIR%\frontend"

echo ========================================================
echo   QA STUDIO — Iniciando servicios (Backend + Frontend)
echo ========================================================
echo.

powershell -NoProfile -Command "if ((Test-NetConnection -ComputerName 127.0.0.1 -Port 8010 -WarningAction SilentlyContinue).TcpTestSucceeded) { exit 0 } else { exit 1 }"
if %errorlevel%==0 (
    echo [OK] Backend ya esta activo en http://127.0.0.1:8010
) else (
    echo [1/2] Aplicando migraciones y arrancando Backend en Ubuntu (WSL2 + gVisor, solo 127.0.0.1:8010)...
    start "QA Studio - Backend (Ubuntu gVisor)" /D "%BACKEND_DIR%" wsl.exe -d Ubuntu --cd "%BACKEND_DIR%" -- bash -c "source .venv-linux/bin/activate && alembic upgrade head && uvicorn app.main:app --reload --host 127.0.0.1 --port 8010; echo ''; read -p 'Backend detenido. Presiona Enter para cerrar...'"
)

powershell -NoProfile -Command "if ((Test-NetConnection -ComputerName 127.0.0.1 -Port 5199 -WarningAction SilentlyContinue).TcpTestSucceeded) { exit 0 } else { exit 1 }"
if %errorlevel%==0 (
    echo [OK] Frontend ya esta activo en http://127.0.0.1:5199
) else (
    echo [2/2] Iniciando Frontend en 127.0.0.1:5199...
    start "QA Studio - Frontend (Vite)" /D "%FRONTEND_DIR%" cmd /k npm.cmd run dev
)

echo.
echo Esperando a que QA Studio responda...
powershell -NoProfile -Command "$ready=$false; for($i=0; $i -lt 30; $i++){ try { $h = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:8010/api/v1/health; $f = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:5199/; if($h.StatusCode -eq 200 -and $f.StatusCode -eq 200){ $ready=$true; break } } catch {}; Start-Sleep -Seconds 1 }; if($ready){ Write-Host '[LISTO] QA Studio operativo en http://127.0.0.1:5199/' -ForegroundColor Green } else { Write-Host '[AVISO] Los servicios siguen iniciando; revisa las ventanas abiertas.' -ForegroundColor Yellow }"

start "" "http://127.0.0.1:5199/"
echo.
echo Puedes cerrar esta ventana del iniciador (deja abiertas las ventanas de Backend y Frontend).
timeout /t 4 >nul
