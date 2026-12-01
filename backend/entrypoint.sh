#!/bin/sh
set -e

if [ "$1" = "prepare" ]; then
    shift
    echo "Executing prepare command with args: $*..."
    exec python -m app.cli.prepare "$@"
fi

if [ "$1" = "ops" ]; then
    shift
    OPS_CMD="${1:-}"
    if [ -z "$OPS_CMD" ]; then
        echo "Unknown ops command: " >&2
        exit 2
    fi
    shift
    case "$OPS_CMD" in
        resend-notifications)
            exec python -m app.cli.resend_trial_notifications "$@"
            ;;
        change-plan)
            exec python -m app.cli.change_plan "$@"
            ;;
        export-leads)
            exec python -m app.cli.export_leads_csv "$@"
            ;;
        export-accounts)
            exec python -m app.cli.export_accounts_csv "$@"
            ;;
        set-admin)
            exec python -m app.cli.set_admin "$@"
            ;;
        *)
            echo "Unknown ops command: $OPS_CMD" >&2
            exit 2
            ;;
    esac
fi

if [ "$#" -gt 0 ]; then
    exec "$@"
fi

ENV_LOWER=$(echo "${ENV:-development}" | tr '[:upper:]' '[:lower:]')
if [ "$ENV_LOWER" = "production" ] || [ "$ENV_LOWER" = "prod" ]; then
    PORT="${PORT:-8000}"
    echo "Starting Uvicorn API server in production mode on port ${PORT} (workers=1, no-reload)..."
    exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT}" --workers 1
else
    echo "Applying database migrations..."
    alembic upgrade head

    echo "Starting Uvicorn API server..."
    exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
fi
