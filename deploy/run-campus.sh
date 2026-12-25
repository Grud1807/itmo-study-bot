#!/bin/sh
# From a private directory outside public_html. Safe to invoke periodically via cron.
set -eu
umask 077
cd "$(dirname "$0")/.."
mkdir -p data
export PYTHONPATH="$PWD/src"
exec .venv/bin/python -Bu -m studybot.campus
