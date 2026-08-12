# =============================================================================
# CyberForge frontend image
#
# Builds the SPA, then serves it from nginx. nginx also reverse-proxies /api to
# the backend, so the browser sees one origin — which keeps cookies first-party
# and makes CORS irrelevant in production (ADR-0022).
# =============================================================================

# --------------------------------------------------------------- builder ----
FROM node:22-alpine AS builder

WORKDIR /build

# Workspace manifests first, so `npm ci` is cached independently of source.
COPY package.json package-lock.json* ./
COPY apps/frontend/package.json ./apps/frontend/package.json
COPY packages/shared-types/package.json ./packages/shared-types/package.json
COPY sdk/typescript/package.json ./sdk/typescript/package.json

# `npm ci` when a lockfile is present (reproducible); fall back to `install`
# so the image still builds in a fresh clone that has not run npm yet.
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi

COPY apps/frontend ./apps/frontend
COPY packages/shared-types ./packages/shared-types
COPY sdk/typescript ./sdk/typescript

# Empty base URL => same-origin requests, proxied by nginx below.
ARG VITE_API_BASE_URL=""
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}

RUN npm run build --workspace @cyberforge/frontend

# --------------------------------------------------------------- runtime ----
FROM nginx:1.27-alpine AS runtime

RUN apk add --no-cache curl \
    && rm -rf /usr/share/nginx/html/*

COPY --from=builder /build/apps/frontend/dist /usr/share/nginx/html
COPY docker/frontend/nginx.conf /etc/nginx/conf.d/default.conf

# nginx:alpine ships an unprivileged `nginx` user; give it the directories it
# needs so the server does not have to run as root.
RUN touch /var/run/nginx.pid \
    && chown -R nginx:nginx /var/cache/nginx /var/run/nginx.pid /usr/share/nginx/html

USER nginx

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=4s --start-period=10s --retries=3 \
    CMD curl -fsS http://localhost:8080/healthz || exit 1

CMD ["nginx", "-g", "daemon off;"]
