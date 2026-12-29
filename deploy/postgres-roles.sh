#!/bin/sh
# Evolution and n8n get their own non-superuser roles, each owning only its own database, so a compromised
# gateway or workflow engine can't read the app's data. Idempotent.
# Fresh volume: runs automatically from docker-entrypoint-initdb.d.
# Existing volume: docker compose up -d postgres && docker compose exec postgres sh /docker-entrypoint-initdb.d/20-roles.sh
set -eu
: "${EVOLUTION_DB_PASSWORD:?set it in .env}" "${N8N_DB_PASSWORD:?set it in .env}"
PSQL="psql -v ON_ERROR_STOP=1 -q --username $POSTGRES_USER"

for svc in evolution n8n; do
  case $svc in evolution) pw=$EVOLUTION_DB_PASSWORD ;; n8n) pw=$N8N_DB_PASSWORD ;; esac
  $PSQL -d postgres -v role="$svc" -v pw="$pw" <<'SQL'
SELECT format('CREATE ROLE %I LOGIN', :'role') WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'role') \gexec
ALTER ROLE :"role" WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'pw';
SELECT format('CREATE DATABASE %I', :'role') WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'role') \gexec
ALTER DATABASE :"role" OWNER TO :"role";
REVOKE CONNECT ON DATABASE :"role" FROM PUBLIC;
SQL
  # Hand over what the service already created while it ran as the superuser (existing volumes).
  $PSQL -d "$svc" -v role="$svc" <<'SQL'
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

# Only the app's own superuser reaches the app databases.
for db in "${POSTGRES_DB:-app}" app_test; do
  $PSQL -d postgres -c "REVOKE CONNECT ON DATABASE \"$db\" FROM PUBLIC" 2>/dev/null || true
done
