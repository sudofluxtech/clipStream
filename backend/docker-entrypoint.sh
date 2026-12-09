#!/bin/sh
# Optional start-up tasks, controlled by environment variables.
# In the cloud, migrations run ONCE from the CI/CD pipeline (not in every replica).
set -e

if [ "${RUN_MIGRATIONS:-0}" = "1" ]; then
  python manage.py migrate --noinput
fi

if [ "${INIT_STORAGE:-0}" = "1" ]; then
  python manage.py init_storage
fi

exec "$@"
