# syntax=docker/dockerfile:1.7
# Astra Migrate web app: the static build served by unprivileged nginx, which also reverse-proxies /api/ to the
# API so the browser only ever talks to one origin (the app calls same-origin /api/v1).
#
# Build from the repository root:
#   docker build -f infra/docker/web.Dockerfile -t astra-migrate-web:<version> .
#
# One image serves every deployment. The OIDC settings the app reads at build time (import.meta.env.VITE_*) are
# built as placeholders and filled in when the container starts (infra/docker/web/40-astra-web.sh), from:
#   ASTRA_OIDC_AUTHORITY (required), ASTRA_OIDC_CLIENT_ID (required), ASTRA_OIDC_REDIRECT_URI,
#   ASTRA_OIDC_MFA_ACR_VALUES, ASTRA_API_UPSTREAM (required, e.g. http://api:8000)
# Base images are pinned by digest; refresh them deliberately (docker buildx imagetools inspect <tag>).

ARG NODE_IMAGE=node:24.23.0-bookworm-slim@sha256:f3690d9da7fcdea20facb2f14f08cbd0f6e442164d8b4bae44f11e850597b48f
ARG NGINX_IMAGE=nginxinc/nginx-unprivileged:1.31.7-alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e

# ---------------------------------------------------------------- build
FROM ${NODE_IMAGE} AS build
WORKDIR /src/apps/web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web/ ./
# Placeholders replaced at container start. Process environment wins over any .env file in Vite.
ENV VITE_OIDC_AUTHORITY=__ASTRA_OIDC_AUTHORITY__ \
    VITE_OIDC_CLIENT_ID=__ASTRA_OIDC_CLIENT_ID__ \
    VITE_OIDC_REDIRECT_URI=__ASTRA_OIDC_REDIRECT_URI__ \
    VITE_OIDC_MFA_ACR_VALUES=__ASTRA_OIDC_MFA_ACR_VALUES__
RUN npm run build \
 && find dist -name '*.map' -delete \
 && node -e "const fs=require('fs'),c=require('crypto');const h=fs.readFileSync('dist/index.html','utf8');\
const s=[...h.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m=>\"'sha256-\"+c.createHash('sha256').update(m[1]).digest('base64')+\"'\");\
fs.writeFileSync('dist/.csp-script-hashes',s.join(' '));" \
 && grep -rq "__ASTRA_OIDC_AUTHORITY__" dist/assets

# ---------------------------------------------------------------- runtime
FROM ${NGINX_IMAGE} AS runtime
LABEL org.opencontainers.image.title="astra-migrate-web" \
      org.opencontainers.image.description="Astra Migrate web app behind hardened nginx"
# Pristine build output is read-only; the configured copy is rendered into /tmp at every start.
COPY --from=build --chown=root:root /src/apps/web/dist /opt/astra-web/dist
COPY --chown=root:root infra/docker/web/nginx.conf /etc/nginx/nginx.conf
COPY --chown=root:root infra/docker/web/security-headers.conf /etc/nginx/astra/security-headers.conf
COPY --chown=root:root infra/docker/web/site.conf.template /etc/nginx/astra/site.conf.template
COPY --chown=root:root --chmod=0755 infra/docker/web/40-astra-web.sh /docker-entrypoint.d/40-astra-web.sh
# nginx-unprivileged runs as uid 101; the stock default site is replaced by site.conf.template.
USER root
RUN rm -f /etc/nginx/conf.d/default.conf /docker-entrypoint.d/20-envsubst-on-templates.sh
USER 101
EXPOSE 8080
# /tmp holds the rendered site and nginx temp files (read-only root file system in the clouds).
VOLUME ["/tmp"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1
