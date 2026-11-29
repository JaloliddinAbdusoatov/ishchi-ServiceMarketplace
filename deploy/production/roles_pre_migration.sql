\set ON_ERROR_STOP on
BEGIN READ ONLY;
DO $guard$
DECLARE r record;
BEGIN
 IF current_database() <> 'ishchi_marketplace_production' OR session_user <> 'postgres'
    OR inet_client_addr() IS NOT NULL THEN
    RAISE EXCEPTION 'Pre-migration check requires local postgres peer session on exact target database';
 END IF;
 IF EXISTS (SELECT FROM pg_tables WHERE schemaname='public') THEN
    RAISE EXCEPTION 'Pre-migration target public schema must be empty';
 END IF;
 FOR r IN SELECT * FROM pg_roles WHERE rolname IN ('ishchi_prod_app','ishchi_prod_owner','ishchi_prod_backup','ishchi_prod_migrator') LOOP
   IF r.rolsuper OR r.rolreplication OR r.rolcreatedb OR r.rolcreaterole OR r.rolbypassrls THEN
      RAISE EXCEPTION 'Forbidden role privilege flags on %', r.rolname;
   END IF;
   IF r.rolname = 'ishchi_prod_owner' AND r.rolcanlogin THEN
      RAISE EXCEPTION 'Schema owner must remain NOLOGIN';
   END IF;
   IF r.rolname IN ('ishchi_prod_app','ishchi_prod_backup') AND NOT r.rolcanlogin THEN
      RAISE EXCEPTION 'Service role % must permit SCRAM TLS login', r.rolname;
   END IF;
 END LOOP;
 IF (SELECT count(*) FROM pg_roles WHERE rolname IN ('ishchi_prod_app','ishchi_prod_owner','ishchi_prod_backup','ishchi_prod_migrator')) <> 4
    OR NOT EXISTS (SELECT FROM pg_auth_members WHERE member='ishchi_prod_migrator'::regrole
      AND roleid='ishchi_prod_owner'::regrole AND set_option AND NOT inherit_option AND NOT admin_option)
    OR EXISTS (SELECT FROM pg_auth_members WHERE member IN ('ishchi_prod_app'::regrole,'ishchi_prod_backup'::regrole,'ishchi_prod_owner'::regrole))
    OR EXISTS (SELECT FROM pg_auth_members WHERE member='ishchi_prod_migrator'::regrole AND roleid <> 'ishchi_prod_owner'::regrole)
    OR has_schema_privilege('ishchi_prod_app','public','CREATE')
    OR has_schema_privilege('ishchi_prod_backup','public','CREATE')
    OR (SELECT nspowner FROM pg_namespace WHERE nspname='public') <> 'ishchi_prod_owner'::regrole
 THEN RAISE EXCEPTION 'Pre-migration role lifecycle invariant mismatch'; END IF;
END $guard$;
ROLLBACK;
