@echo off
title QA Studio - Detener servicios

echo Deteniendo QA Studio (Runner 8090 + Backend 8010 + Frontend 5199)...

wsl.exe -d Ubuntu -- bash -lc "pkill -f '[u]vicorn.*8090' || true; pkill -f '[u]vicorn.*8010' || true; fuser -k 8090/tcp 8010/tcp 2>/dev/null || true" >nul 2>&1

powershell -NoProfile -Command "$conns = Get-NetTCPConnection -LocalPort 5199 -State Listen -ErrorAction SilentlyContinue; foreach($c in $conns){ Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue }"

echo [OK] Servicios de QA Studio detenidos.
ping -n 3 127.0.0.1 >nul
