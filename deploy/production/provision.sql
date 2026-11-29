\set ON_ERROR_STOP on
BEGIN;
DO $$ BEGIN
 IF current_database() <> 'ishchi_marketplace_production' OR session_user <> 'postgres'
    OR inet_client_addr() IS NOT NULL OR EXISTS (SELECT FROM pg_tables WHERE schemaname='public')
 THEN RAISE EXCEPTION 'Expected empty production database and local bootstrap operator'; END IF;
END $$;
CREATE ROLE ishchi_prod_owner NOLOGIN;
CREATE ROLE ishchi_prod_migrator LOGIN NOINHERIT;
CREATE ROLE ishchi_prod_app LOGIN NOINHERIT;
CREATE ROLE ishchi_prod_backup LOGIN NOINHERIT;
GRANT ishchi_prod_owner TO ishchi_prod_migrator WITH ADMIN FALSE, INHERIT FALSE, SET TRUE;
ALTER ROLE ishchi_prod_app SET search_path TO pg_catalog, public;
ALTER ROLE ishchi_prod_backup SET statement_timeout TO '15min';
ALTER SCHEMA public OWNER TO ishchi_prod_owner;
REVOKE ALL ON DATABASE ishchi_marketplace_production FROM PUBLIC;
GRANT CONNECT ON DATABASE ishchi_marketplace_production TO ishchi_prod_app, ishchi_prod_migrator, ishchi_prod_backup;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO ishchi_prod_app, ishchi_prod_backup;
ALTER DEFAULT PRIVILEGES FOR ROLE ishchi_prod_owner REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
COMMIT;
