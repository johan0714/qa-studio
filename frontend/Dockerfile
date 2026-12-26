# Etapa 1: compilación de producción Vite + TypeScript (Node 24 LTS compatible con Vitest 5 / jsdom 31)
FROM node:24-alpine AS builder

WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run build

# Etapa 2: Nginx sin privilegios sirviendo SPA + proxy seguro hacia el backend
FROM nginxinc/nginx-unprivileged:1.27-alpine

COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /src/dist /usr/share/nginx/html

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1
