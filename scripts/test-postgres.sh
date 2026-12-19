#!/usr/bin/env bash
# Локальная одноразовая БД. Не используем адрес, порт и базу из настроек сервиса.
set -euo pipefail
cd "$(dirname "$0")/.."
python=${PYTHON:-.venv/bin/python}
bin=${PG_BINDIR:-"$PWD/.venv/pg16/bin"}
if [[ ! -x "$bin/initdb" || ! -x "$bin/pg_ctl" ]]; then
    echo "Укажите PG_BINDIR с initdb и pg_ctl PostgreSQL 16" >&2
    exit 1
fi
work=$(mktemp -d /tmp/schedule-pg.XXXXXXXX)
cleanup() {
    if [[ -f "$work/data/postmaster.pid" ]]; then
        "$bin/pg_ctl" -D "$work/data" -m fast -w stop || return 1
    fi
    rm -rf -- "$work"
}
trap cleanup EXIT
export DB_ENGINE=postgres DB_HOST="$work" DB_PORT=5432 DB_USER=schedule DB_PASSWORD="" DB_NAME=postgres
"$bin/initdb" -D "$work/data" -U "$DB_USER" --locale=C --encoding=UTF8 --auth-local=trust --auth-host=reject >/dev/null
"$bin/pg_ctl" -D "$work/data" -l "$work/server.log" -o "-h '' -k $work -p $DB_PORT" -w start || {
    cat "$work/server.log" >&2
    exit 1
}
"$python" manage.py migrate timetable 0007 --noinput
"$python" manage.py migrate --noinput
"$python" manage.py migrate --check
"$python" -m pytest -q tests_web "$@"
