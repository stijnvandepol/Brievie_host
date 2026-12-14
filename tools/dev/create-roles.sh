#!/usr/bin/env bash
# Creates the Brievie roles and the database on a PostgreSQL that development and CI start
# themselves (docker-compose.dev.yml mounts this file into /docker-entrypoint-initdb.d, and
# the CI jobs of the backend run it against their service). An installation does not use it:
# the image's own start (`apps.installer.database`) makes the roles there.
#
# brievie_owner owns the schema and runs migrations. It is not a superuser and has no
# BYPASSRLS, so forced row-level security applies to it as well.
# brievie_app serves requests and may only read and write rows.
# brievie_backup only reads, past row-level security, for pg_dump.
# Runs once, as the PostgreSQL superuser; the back-up role part may run again.
set -euo pipefail

: "${BRIEVIE_OWNER_PASSWORD:?BRIEVIE_OWNER_PASSWORD is required}"
: "${BRIEVIE_APP_PASSWORD:?BRIEVIE_APP_PASSWORD is required}"
: "${BRIEVIE_BACKUP_DB_PASSWORD:?BRIEVIE_BACKUP_DB_PASSWORD is required}"

superuser=(--username "${POSTGRES_USER:-postgres}" --dbname "${POSTGRES_DB:-postgres}")

# A psql \set line for variable $1 with value $2, written by bash built-ins only: the
# passwords reach psql on stdin, never as an argument (visible in the process list).
# Inside psql's single quotes a backslash is escaped and a quote doubled.
set_line() {
    local value=${2//\\/\\\\}
    value=${value//\'/\'\'}
    printf '\\set %s '"'"'%s'"'"'\n' "$1" "$value"
}

{
    set_line owner_password "$BRIEVIE_OWNER_PASSWORD"
    set_line app_password "$BRIEVIE_APP_PASSWORD"
    cat <<'SQL'
CREATE ROLE brievie_owner LOGIN CREATEDB NOSUPERUSER NOCREATEROLE NOBYPASSRLS
    PASSWORD :'owner_password';
CREATE ROLE brievie_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
    PASSWORD :'app_password';
CREATE DATABASE brievie OWNER brievie_owner;
REVOKE ALL ON DATABASE brievie FROM PUBLIC;
GRANT CONNECT ON DATABASE brievie TO brievie_app;

\connect brievie
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO brievie_app;
ALTER DEFAULT PRIVILEGES FOR ROLE brievie_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO brievie_app;
ALTER DEFAULT PRIVILEGES FOR ROLE brievie_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO brievie_app;
SQL
} | psql -v ON_ERROR_STOP=1 "${superuser[@]}"

# The read-only back-up role. BYPASSRLS so pg_dump reads every workspace past forced
# row-level security; the application's roles never have it. pg_read_all_data gives SELECT
# on every table and nothing else; INHERIT makes that membership apply without SET ROLE.
{
    set_line backup_password "$BRIEVIE_BACKUP_DB_PASSWORD"
    cat <<'SQL'
SET client_min_messages = warning;
SELECT 'CREATE ROLE brievie_backup'
    WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'brievie_backup')\gexec
ALTER ROLE brievie_backup LOGIN BYPASSRLS NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT
    PASSWORD :'backup_password';
GRANT CONNECT ON DATABASE brievie TO brievie_backup;
GRANT pg_read_all_data TO brievie_backup;
SQL
} | psql -v ON_ERROR_STOP=1 "${superuser[@]}"
