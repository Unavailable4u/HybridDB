#!/usr/bin/env bash
# Starts the agent beside PostgreSQL. The agent is a separate, unprivileged process,
# so a slow or failed model call cannot stall the database.
set -Eeuo pipefail

if [ "${1:-}" = "postgres" ]; then
  (
    while true; do
      # TCP answers only after first-time initialisation has finished.
      if pg_isready -q -h 127.0.0.1; then
        env -u POSTGRES_PASSWORD PYTHONPATH=/opt/hybriddb PYTHONUNBUFFERED=1 \
          gosu hybriddb_agent python3 -m hybriddb_agent || true
      fi
      sleep 5
    done &
  )
fi

# The database process does not need the model key.
exec env -u LLM_API_KEY docker-entrypoint.sh "$@"
