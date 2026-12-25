#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
if [ ! -f cert.pem ] || [ ! -f key.pem ]; then
    printf '[req]\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\n[ext]\nsubjectAltName=DNS:localhost,IP:127.0.0.1\nbasicConstraints=critical,CA:TRUE\n' > tls.cnf
    openssl req -x509 -newkey rsa:2048 -nodes -days 90 -keyout key.pem -out cert.pem -subj /CN=localhost -config tls.cnf
fi
if [ -z "${ADMIN_PASSWORD:-}" ]; then
    [ -f .initial-password ] || openssl rand -hex 10 > .initial-password
    export ADMIN_PASSWORD="$(cat .initial-password)"
    echo 'Пароль для первого входа сохранён в .initial-password'
fi
if [ -z "${PYTHON:-}" ]; then
    PYTHON=python3
    if [ -x .venv/bin/python ]; then PYTHON=.venv/bin/python
    elif [ -x ../../RCS/.venv/bin/python ]; then PYTHON=../../RCS/.venv/bin/python; fi
fi
exec "$PYTHON" -m uvicorn main:app --host "${BIND:-127.0.0.1}" --port 8443 --ssl-keyfile key.pem --ssl-certfile cert.pem --no-access-log
