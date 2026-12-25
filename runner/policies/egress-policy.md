# Política de Red de Salida del Runner Aislado

- Por defecto, toda auditoría se ejecuta con `--network none`.
- Cuando la Fase 3 requiera instalar dependencias, el nodo Linux debe usar una red temporal
  `qa-egress-<sandbox_id>` filtrada por firewall/proxy con **allowlist** explícita.
- Rangos permanentemente bloqueados (verificados por `policy.py`):
  - `127.0.0.0/8` (loopback host)
  - `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16` (redes privadas/LAN)
  - `169.254.0.0/16` (metadata cloud)
- El tráfico entre sandboxes de distintos proyectos está prohibido.
