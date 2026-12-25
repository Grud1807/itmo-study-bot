#!/bin/sh
# Cron launches this check every two minutes. The lock lasts for the bot's lifetime.
set -eu
umask 077
cd "$(dirname "$0")/.."
test -f .env && test -f data/itmo_telegram.session && test -f data/courses.sqlite3 || exit 0
test ! -e data/paused || exit 0
exec 9>data/watch.lock
flock -n 9 || exit 0
if [ -f data/service.log ] && [ "$(wc -c <data/service.log)" -gt 1048576 ]; then
    mv data/service.log data/service.previous.log
fi
exec sh deploy/run-campus.sh >>data/service.log 2>&1
