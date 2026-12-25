#!/bin/zsh
set -eu
cd "$(dirname "$0")"
if [[ -f data/server-active ]]; then
    echo "Бот уже работает на SprintHost. Открой Telegram и отправь /help."
    exit 0
fi
export PYTHONPATH="$PWD/src"
exec .venv/bin/python -B scripts/authorize_telegram.py --test
