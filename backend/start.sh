#!/bin/sh
set -e
# For hosts that run a single container, such as Hugging Face Spaces.
if [ "$MIGRATE_ON_START" = "true" ]; then alembic upgrade head; fi
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
