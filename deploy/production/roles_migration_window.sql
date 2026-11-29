\set ON_ERROR_STOP on
BEGIN READ ONLY;
DO $guard$
DECLARE r record;
BEGIN
 IF current_database() <> 'ishchi_marketplace_production' OR session_user <> 'postgres'
    OR inet_client_addr() IS NOT NULL THEN
    RAISE EXCEPTION 'Migration-window check requires local postgres peer session on exact target database';
 END IF;
 FOR r IN SELECT * FROM pg_roles WHERE rolname IN ('ishchi_prod_app','ishchi_prod_owner','ishchi_prod_backup','ishchi_prod_migrator') LOOP
   IF r.rolsuper OR r.rolreplication OR r.rolcreatedb OR r.rolcreaterole OR r.rolbypassrls
      OR r.rolcanlogin <> (r.rolname <> 'ishchi_prod_owner') THEN
      RAISE EXCEPTION 'Active migration-window role attributes mismatch for %', r.rolname;
   END IF;
 END LOOP;
 IF (SELECT count(*) FROM pg_roles WHERE rolname IN ('ishchi_prod_app','ishchi_prod_owner','ishchi_prod_backup','ishchi_prod_migrator')) <> 4
    OR NOT EXISTS (SELECT FROM pg_auth_members WHERE member='ishchi_prod_migrator'::regrole
      AND roleid='ishchi_prod_owner'::regrole AND set_option AND NOT inherit_option AND NOT admin_option)
    OR EXISTS (SELECT FROM pg_auth_members WHERE member IN ('ishchi_prod_app'::regrole,'ishchi_prod_backup'::regrole,'ishchi_prod_owner'::regrole))
    OR EXISTS (SELECT FROM pg_auth_members WHERE member='ishchi_prod_migrator'::regrole AND roleid <> 'ishchi_prod_owner'::regrole)
    OR has_schema_privilege('ishchi_prod_app','public','CREATE')
    OR has_schema_privilege('ishchi_prod_backup','public','CREATE')
 THEN RAISE EXCEPTION 'Active migration-window role membership/grant mismatch'; END IF;
END $guard$;
ROLLBACK;
