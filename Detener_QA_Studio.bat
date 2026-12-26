@echo off
chcp 65001 >nul
title QA Studio - Detener servicios

echo Deteniendo QA Studio (Runner 8090 + Backend 8010 + Frontend 5199)...

wsl.exe -d Ubuntu -- bash -lc "pkill -f 'uvicorn runner.service.app:app' || true; pkill -f 'uvicorn app.main:app' || true" >nul 2>&1

powershell -NoProfile -Command "$conns = Get-NetTCPConnection -LocalPort 5199 -State Listen -ErrorAction SilentlyContinue; foreach($c in $conns){ Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue }"

echo [OK] Servicios de QA Studio detenidos.
timeout /t 3 >nul
