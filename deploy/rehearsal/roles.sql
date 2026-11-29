\set ON_ERROR_STOP on
BEGIN READ ONLY;
DO $guard$
DECLARE r record;
BEGIN
 IF current_database() <> 'ishchi_marketplace_rehearsal_v3' OR session_user <> 'postgres'
    OR inet_client_addr() IS NOT NULL THEN
    RAISE EXCEPTION 'Post-migration check requires local postgres peer session on exact target database';
 END IF;
 FOR r IN SELECT * FROM pg_roles WHERE rolname IN ('ishchi_rh3_app','ishchi_rh3_owner','ishchi_rh3_backup','ishchi_rh3_migrator') LOOP
   IF r.rolsuper OR r.rolreplication OR r.rolcreatedb OR r.rolcreaterole OR r.rolbypassrls THEN
      RAISE EXCEPTION 'Forbidden role privilege flags on %', r.rolname;
   END IF;
   IF r.rolname IN ('ishchi_rh3_owner','ishchi_rh3_migrator') AND r.rolcanlogin THEN
      RAISE EXCEPTION 'Post-migration role % must be NOLOGIN', r.rolname;
   END IF;
   IF r.rolname IN ('ishchi_rh3_app','ishchi_rh3_backup') AND NOT r.rolcanlogin THEN
      RAISE EXCEPTION 'Runtime/backup role % must allow login', r.rolname;
   END IF;
 END LOOP;
 IF EXISTS (SELECT FROM pg_stat_activity WHERE usename='ishchi_rh3_migrator') THEN
    RAISE EXCEPTION 'Active migrator sessions remain open after migration window';
 END IF;
 IF (SELECT count(*) FROM pg_roles WHERE rolname IN ('ishchi_rh3_app','ishchi_rh3_owner','ishchi_rh3_backup','ishchi_rh3_migrator')) <> 4
    OR NOT EXISTS (SELECT FROM pg_auth_members WHERE member='ishchi_rh3_migrator'::regrole
      AND roleid='ishchi_rh3_owner'::regrole AND set_option AND NOT inherit_option AND NOT admin_option)
    OR EXISTS (SELECT FROM pg_auth_members WHERE member IN ('ishchi_rh3_app'::regrole,'ishchi_rh3_backup'::regrole,'ishchi_rh3_owner'::regrole))
    OR EXISTS (SELECT FROM pg_auth_members WHERE member='ishchi_rh3_migrator'::regrole AND roleid <> 'ishchi_rh3_owner'::regrole)
    OR has_schema_privilege('ishchi_rh3_app','public','CREATE')
    OR has_schema_privilege('ishchi_rh3_backup','public','CREATE')
    OR EXISTS (SELECT FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind IN ('r','p','S','v')
       AND relowner <> 'ishchi_rh3_owner'::regrole)
    OR EXISTS (SELECT FROM pg_proc WHERE pronamespace='public'::regnamespace
       AND (prosecdef OR proowner <> 'ishchi_rh3_owner'::regrole))
    OR EXISTS (SELECT FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind IN ('r','p')
       AND (NOT has_table_privilege('ishchi_rh3_backup',oid,'SELECT') OR
       has_table_privilege('ishchi_rh3_backup',oid,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')))
    OR has_column_privilege('ishchi_rh3_app','public.accounts_user','is_staff','UPDATE')
    OR has_column_privilege('ishchi_rh3_app','public.accounts_user','is_superuser','UPDATE')
    OR has_column_privilege('ishchi_rh3_app','public.accounts_user','role','UPDATE')
    OR has_column_privilege('ishchi_rh3_app','public.accounts_user','id','UPDATE')
    OR has_table_privilege('ishchi_rh3_app','public.accounts_user','DELETE,TRUNCATE')
    OR (SELECT count(*) FROM public.django_migrations) <> 56
    OR NOT EXISTS (SELECT FROM public.django_migrations WHERE app='orders' AND name='0009_private_direct_recipient')
    OR NOT EXISTS (SELECT FROM public.django_migrations WHERE app='accounts' AND name='0002_accounts_user_privilege_guard')
    OR NOT EXISTS (SELECT FROM public.django_migrations WHERE app='accounts' AND name='0003_accountdeletionaudit_erased_media_keys')
 THEN RAISE EXCEPTION 'Post-migration ownership, grants, role lifecycle or migration count mismatch'; END IF;
END $guard$;
ROLLBACK;
