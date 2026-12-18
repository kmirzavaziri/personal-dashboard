#!/usr/bin/env sh
set -e

exec gunicorn "webapp:create_wsgi()" \
  --bind "0.0.0.0:${PORT:-8080}" \
  --workers 1 --threads 8 --timeout 120 --graceful-timeout 30
