#!/bin/sh
# Entrypoint for the API image. The first argument selects the role; the rest is passed through.
#
# Deployment-time files that the platform reads from disk are passed as environment variables so that
# no cloud needs a file mount for them (written to /tmp, which is the only writable path besides /data):
#   ASTRA_REGIONS_YAML  content of the regions file (YAML or JSON) -> ASTRA_REGIONS_FILE
#   ASTRA_DB_CA_PEM     CA bundle that signs the PostgreSQL server certificate -> PGSSLROOTCERT
# PGSSLMODE (libpq) applies to every database connection the platform opens; IaC sets verify-full.
set -eu

role="${1:-api}"
[ "$#" -gt 0 ] && shift

umask 027
runtime_dir="${TMPDIR:-/tmp}/astra"
mkdir -p "$runtime_dir"

if [ -n "${ASTRA_REGIONS_YAML:-}" ]; then
    printf '%s\n' "$ASTRA_REGIONS_YAML" > "$runtime_dir/regions.yaml"
    export ASTRA_REGIONS_FILE="$runtime_dir/regions.yaml"
fi
if [ -n "${ASTRA_DB_CA_PEM:-}" ]; then
    printf '%s\n' "$ASTRA_DB_CA_PEM" > "$runtime_dir/db-ca.pem"
    export PGSSLROOTCERT="$runtime_dir/db-ca.pem"
fi
printf '%s\n' "$role" > "$runtime_dir/role"

case "$role" in
    api)
        # The API is reachable only through the web tier's reverse proxy (internal ingress), so forwarded
        # headers are trusted from the addresses in ASTRA_FORWARDED_ALLOW_IPS (default: loopback only).
        exec uvicorn astra_migrate.api.app:app \
            --host 0.0.0.0 --port "${ASTRA_API_PORT:-8000}" \
            --proxy-headers --forwarded-allow-ips "${ASTRA_FORWARDED_ALLOW_IPS:-127.0.0.1}" \
            --no-server-header --timeout-graceful-shutdown 30 "$@"
        ;;
    worker)
        exec python -m astra_migrate.jobs --workers "${ASTRA_WORKER_THREADS:-2}" "$@"
        ;;
    migrate)
        cd /app/platform
        exec python -m alembic upgrade head "$@"
        ;;
    bootstrap)
        exec python /app/infra/bootstrap/astra_bootstrap.py "$@"
        ;;
    *)
        exec "$role" "$@"
        ;;
esac
