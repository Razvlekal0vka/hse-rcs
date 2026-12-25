#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ] && [ ! -x ../../RCS/.venv/bin/python ]; then
    if command -v uv >/dev/null 2>&1; then
        uv venv --python 3.12
        uv pip install --python .venv/bin/python -r requirements.txt
    else
        python3.12 -m venv .venv
        .venv/bin/python -m pip install -r requirements.txt
    fi
fi
(
    for i in $(seq 1 45); do
        if [ -f cert.pem ] && curl -fsS --cacert cert.pem https://localhost:8443/ >/dev/null 2>&1; then
            printf '\nЛогин admin · Начальный пароль в .initial-password\n'
            open -t .initial-password
            open https://localhost:8443
            exit
        fi
        sleep 1
    done
) &
exec sh run.sh
