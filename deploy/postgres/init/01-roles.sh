#!/bin/sh
# Runs once on first Postgres start. Creates the login roles used by the
# services; table grants come from migrations (granted to pp_app).
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v api_pw="$PP_API_DB_PASSWORD" -v worker_pw="$PP_WORKER_DB_PASSWORD" <<'SQL'
CREATE ROLE pp_app NOLOGIN;
CREATE ROLE pp_api LOGIN PASSWORD :'api_pw' IN ROLE pp_app;
CREATE ROLE pp_worker LOGIN PASSWORD :'worker_pw' IN ROLE pp_app;
SQL
