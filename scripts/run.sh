#!/bin/bash
# Executa uma coleta usando o virtualenv do projeto. Usado pelo cron/launchd.
set -euo pipefail
cd "$(dirname "$0")/.."
exec ./.venv/bin/python -m bluray_monitor run "$@"
