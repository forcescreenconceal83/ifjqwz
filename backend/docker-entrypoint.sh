#!/bin/sh
# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
set -e

# Apply database migrations before starting the API.
if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  echo "Running database migrations..."
  alembic upgrade head
fi

# Optionally create the first admin from env (skipped if it already exists).
if [ -n "${FIRST_ADMIN_EMAIL:-}" ] && [ -n "${FIRST_ADMIN_PASSWORD:-}" ]; then
  ADMIN_PASSWORD="$FIRST_ADMIN_PASSWORD" python -m app.cli create-user \
    --email "$FIRST_ADMIN_EMAIL" --role admin --if-missing
fi
unset FIRST_ADMIN_PASSWORD ADMIN_PASSWORD

exec "$@"
