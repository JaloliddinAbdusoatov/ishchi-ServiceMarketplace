\set ON_ERROR_STOP on
BEGIN READ ONLY;
DO $check$
DECLARE runtime name := 'ishchi_prod_app';
BEGIN
 IF current_database() <> 'ishchi_marketplace_production' OR session_user <> 'postgres' OR inet_client_addr() IS NOT NULL
 THEN RAISE EXCEPTION 'Unexpected production audit target'; END IF;
 IF EXISTS (SELECT FROM pg_roles WHERE rolname=runtime AND
     (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls))
 OR EXISTS (SELECT FROM pg_auth_members m JOIN pg_roles r ON m.member=r.oid WHERE r.rolname=runtime)
 OR has_database_privilege(runtime,current_database(),'CREATE')
 OR has_database_privilege(runtime,current_database(),'TEMPORARY')
 OR has_schema_privilege(runtime,'public','CREATE')
 OR EXISTS (SELECT FROM pg_class WHERE relnamespace='public'::regnamespace AND relowner=runtime::regrole)
 OR has_table_privilege(runtime,'public.django_migrations','INSERT,UPDATE,DELETE,TRUNCATE')
 OR has_table_privilege(runtime,'public.orders_assignmentevent','UPDATE,DELETE,TRUNCATE')
 OR has_table_privilege(runtime,'public.accounts_user','DELETE,TRUNCATE')
 OR has_column_privilege(runtime,'public.accounts_user','is_staff','UPDATE')
 OR has_column_privilege(runtime,'public.accounts_user','is_superuser','UPDATE')
 OR has_column_privilege(runtime,'public.accounts_user','role','UPDATE')
 OR has_column_privilege(runtime,'public.accounts_user','id','UPDATE')
 OR NOT has_column_privilege(runtime,'public.accounts_user','full_name','UPDATE')
 OR NOT has_column_privilege(runtime,'public.accounts_user','email','UPDATE')
 OR NOT has_column_privilege(runtime,'public.accounts_user','password','UPDATE')
 OR NOT has_column_privilege(runtime,'public.accounts_user','last_login','UPDATE')
 OR NOT has_column_privilege(runtime,'public.accounts_user','token_version','UPDATE')
 OR has_column_privilege(runtime,'public.orders_service_order_assigned_workers','workerprofile_id','UPDATE')
 OR NOT has_column_privilege(runtime,'public.orders_service_order_assigned_workers','status','UPDATE')
 OR EXISTS (SELECT FROM pg_proc WHERE pronamespace='public'::regnamespace AND
     (prosecdef OR proowner <> 'ishchi_prod_owner'::regrole))
 THEN RAISE EXCEPTION 'Production privilege inventory mismatch'; END IF;
 IF NOT EXISTS (SELECT FROM public.django_migrations WHERE app='orders' AND name='0009_private_direct_recipient')
 OR NOT EXISTS (SELECT FROM public.django_migrations WHERE app='accounts' AND name='0002_accounts_user_privilege_guard')
 OR NOT EXISTS (SELECT FROM pg_trigger WHERE tgname='ishchi_accounts_user_privilege_guard' AND NOT tgisinternal AND tgenabled <> 'D')
 OR EXISTS (SELECT FROM pg_trigger WHERE NOT tgisinternal AND tgenabled='D')
 THEN RAISE EXCEPTION 'Migration or trigger verification failed'; END IF;
END $check$;
ROLLBACK;
