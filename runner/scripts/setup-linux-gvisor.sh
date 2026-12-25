#!/usr/bin/env bash
# Script de preparación del nodo Linux (Ubuntu / WSL2) con Docker + gVisor (runsc)
# Ejecutar dentro de Ubuntu (WSL2 o servidor Linux) con permisos sudo.
set -euo pipefail

echo "[1/4] Instalando dependencias base y Docker Engine..."
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg apt-transport-https

if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER"
fi

echo "[2/4] Instalando gVisor (runsc)..."
curl -fsSL https://gvisor.dev/archive.key | sudo gpg --dearmor -o /usr/share/keyrings/gvisor-archive-keyring.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/gvisor-archive-keyring.gpg] https://storage.googleapis.com/gvisor/releases release main" \
  | sudo tee /etc/apt/sources.list.d/gvisor.list >/dev/null
sudo apt-get update
sudo apt-get install -y runsc

echo "[3/4] Registrando runtime 'runsc' en Docker..."
sudo runsc install
sudo systemctl restart docker 2>/dev/null || sudo service docker restart

echo "[4/4] Construyendo imagen base endurecida qa-studio-runner:base..."
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
docker build -f "$REPO_ROOT/runner/images/Dockerfile.base" -t qa-studio-runner:base "$REPO_ROOT/runner/images"

echo "Verificando aislamiento con runsc..."
docker run --rm --runtime=runsc --user 65532:65532 --read-only --cap-drop ALL --network none qa-studio-runner:base
echo "Listo: el nodo Linux con gVisor (runsc) está operativo para QA Studio."
