#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
if [ ! -f .env ]; then
  printf 'DB_PASSWORD=%s\nADMIN_PASSWORD=%s\nDEMO=1\n' "$(openssl rand -hex 18)" "$(openssl rand -hex 10)" > .env
fi
echo 'Адрес https://localhost:8443 · Логин admin · Начальный пароль в .env (ADMIN_PASSWORD)'
docker compose up --build
