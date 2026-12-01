#!/usr/bin/env bash
set -euo pipefail

# Use the caller's dedicated test database, or create one for this run.
if [[ -n "${DATABASE_URL:-}" ]]; then
    exec "${PYTHON:-python3}" -m pytest "$@"
fi

container=$(docker run -d --rm -e POSTGRES_DB=ragforge \
    -e POSTGRES_HOST_AUTH_METHOD=trust --publish 127.0.0.1::5432 pgvector/pgvector:pg16)
trap 'docker stop "$container" >/dev/null' EXIT
port=$(docker inspect --format '{{(index (index .NetworkSettings.Ports "5432/tcp") 0).HostPort}}' "$container")
export DATABASE_URL="postgresql+psycopg://postgres@127.0.0.1:$port/ragforge"
for _ in {1..60}; do
    if docker exec "$container" pg_isready -h 127.0.0.1 -U postgres -q; then
        break
    fi
    sleep 1
done
docker exec "$container" pg_isready -h 127.0.0.1 -U postgres
"${PYTHON:-python3}" -m pytest "$@"
