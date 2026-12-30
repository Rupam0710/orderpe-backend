#!/bin/sh
# The app, Evolution and n8n each get a non-superuser role owning only its own database, so a compromised
# app, gateway or workflow engine can't read the others' data or take over the cluster. Idempotent.
# orderpe_test owns only the throwaway test database; its password is local-only (TEST_DATABASE_URL in tests/conftest.py).
# Fresh volume: runs automatically from docker-entrypoint-initdb.d.
# Existing volume: docker compose up -d postgres && docker compose exec postgres sh /docker-entrypoint-initdb.d/20-roles.sh
set -eu
: "${APP_DB_PASSWORD:?set it in .env}" "${EVOLUTION_DB_PASSWORD:?set it in .env}" "${N8N_DB_PASSWORD:?set it in .env}"
PSQL="psql -v ON_ERROR_STOP=1 -q --username $POSTGRES_USER"

for pair in "orderpe:${POSTGRES_DB:-app}" orderpe_test:app_test evolution:evolution n8n:n8n; do
  role=${pair%%:*} db=${pair#*:}
  case $role in orderpe) pw=$APP_DB_PASSWORD ;; orderpe_test) pw=${APP_TEST_DB_PASSWORD:-orderpe_test} ;;
                evolution) pw=$EVOLUTION_DB_PASSWORD ;; n8n) pw=$N8N_DB_PASSWORD ;; esac
  $PSQL -d postgres -v role="$role" -v db="$db" -v pw="$pw" <<'SQL'
SELECT format('CREATE ROLE %I LOGIN', :'role') WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'role') \gexec
ALTER ROLE :"role" WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'pw';
SELECT format('CREATE DATABASE %I', :'db') WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'db') \gexec
ALTER DATABASE :"db" OWNER TO :"role";
REVOKE CONNECT ON DATABASE :"db" FROM PUBLIC;
SQL
  # Hand over what the service already created while it ran as the superuser (existing volumes).
  $PSQL -d "$db" -v role="$role" <<'SQL'
SELECT set_config('roles.target', :'role', false) AS target \gset
DO $$
DECLARE
  r record;
  target text := current_setting('roles.target');
  me oid := (SELECT oid FROM pg_roles WHERE rolname = current_user);
BEGIN
  FOR r IN SELECT nspname FROM pg_namespace WHERE nspowner = me AND nspname !~ '^pg_' AND nspname <> 'information_schema' LOOP
    EXECUTE format('ALTER SCHEMA %I OWNER TO %I', r.nspname, target);
  END LOOP;
  -- tables first: their serial/identity sequences follow automatically
  FOR r IN SELECT c.oid::regclass AS obj, c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE c.relowner = me AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
           ORDER BY c.relkind = 'S' LOOP
    CONTINUE WHEN r.relkind = 'S' AND NOT EXISTS (SELECT FROM pg_class WHERE oid = r.obj AND relowner = me);
    EXECUTE format('ALTER %s %s OWNER TO %I', CASE r.relkind WHEN 'v' THEN 'VIEW' WHEN 'm' THEN 'MATERIALIZED VIEW' WHEN 'f' THEN 'FOREIGN TABLE'
                   WHEN 'S' THEN 'SEQUENCE' ELSE 'TABLE' END, r.obj, target);
  END LOOP;
  FOR r IN SELECT t.oid::regtype AS obj, t.typtype FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
           WHERE t.typowner = me AND t.typtype IN ('e', 'd', 'r') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
             AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.objid = t.oid AND d.deptype = 'e') LOOP
    EXECUTE format('ALTER %s %s OWNER TO %I', CASE r.typtype WHEN 'd' THEN 'DOMAIN' ELSE 'TYPE' END, r.obj, target);
  END LOOP;
  FOR r IN SELECT p.oid::regprocedure AS obj FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
           WHERE p.proowner = me AND p.prokind IN ('f', 'p') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
             AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e') LOOP
    EXECUTE format('ALTER ROUTINE %s OWNER TO %I', r.obj, target);
  END LOOP;
END $$;
SQL
done
