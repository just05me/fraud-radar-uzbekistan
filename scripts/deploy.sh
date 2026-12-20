#!/usr/bin/env bash
# Update code on the server and rebuild. Data (/opt/fraudradar/data) and .env stay untouched.
set -euo pipefail
HOST="${HOST:-ubuntu@52.59.86.239}"
cd "$(dirname "$0")/.."
rsync -az --exclude .venv --exclude .env --exclude '__pycache__' --exclude .pytest_cache --exclude '/data/' --exclude '/docs/' ./ "$HOST:/opt/fraudradar/"
ssh "$HOST" 'cd /opt/fraudradar && docker compose up -d --build && sleep 15 && docker compose ps && curl -s -o /dev/null -w "health %{http_code}\n" -H "Host: 52-59-86-239.sslip.io" https://52-59-86-239.sslip.io/health'
