#!/usr/bin/env bash
# Set up everything and start the server.  Usage: ./run.sh [path/to/fuel-prices.csv]
set -euo pipefail

prices=data/fuel-prices-for-be-assessment.csv
given=${1:+$(realpath "$1")}
cd "$(dirname "$0")"
[ -z "$given" ] || [ "$given" = "$(realpath -m $prices)" ] || cp "$given" $prices

fail() { echo "$1" >&2; exit 1; }
[ -f $prices ] || fail "Fuel price file missing. Run: ./run.sh path/to/fuel-prices-for-be-assessment.csv"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || fail "Python 3.12 or newer is required."
docker compose version >/dev/null || fail "Docker with Compose is required."

[ -x .venv/bin/pip ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
[ -f .env ] || cp .env.example .env
docker compose up -d --wait
.venv/bin/python manage.py migrate
.venv/bin/python manage.py load_stations
.venv/bin/python manage.py runserver "127.0.0.1:${PORT:-8000}"
