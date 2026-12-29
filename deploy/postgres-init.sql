-- One Postgres, one database per service (the app's own db is POSTGRES_DB). 20-roles.sh then gives
-- evolution and n8n their own roles.
CREATE DATABASE evolution;
CREATE DATABASE n8n;
CREATE DATABASE app_test;
