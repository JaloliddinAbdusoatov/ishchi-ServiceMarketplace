\set ON_ERROR_STOP on
BEGIN;
SET LOCAL ROLE ishchi_prod_owner;
DO $$ BEGIN
 IF current_database() <> 'ishchi_marketplace_production' OR session_user <> 'postgres' OR inet_client_addr() IS NOT NULL
    OR NOT EXISTS (SELECT FROM public.django_migrations WHERE app='orders' AND name='0009_private_direct_recipient')
    OR NOT EXISTS (SELECT FROM public.django_migrations WHERE app='accounts' AND name='0002_accounts_user_privilege_guard')
    OR EXISTS (SELECT FROM pg_proc WHERE pronamespace='public'::regnamespace AND prosecdef)
 THEN RAISE EXCEPTION 'Production identity, migration or function inventory mismatch'; END IF;
END $$;
GRANT SELECT, INSERT ON TABLE public.accounts_deletion_audit TO ishchi_prod_app;
REVOKE ALL ON TABLE public.accounts_user FROM PUBLIC, ishchi_prod_app;
GRANT SELECT, INSERT ON TABLE public.accounts_user TO ishchi_prod_app;
GRANT UPDATE (
    password, last_login, phone_number, email, full_name,
    has_worker_role, has_employer_role, is_phone_verified,
    account_status, is_active, token_version,
    is_anonymized, anonymized_at, updated_at
) ON TABLE public.accounts_user TO ishchi_prod_app;
GRANT SELECT ON TABLE public.accounts_user_groups TO ishchi_prod_app;
GRANT SELECT ON TABLE public.accounts_user_user_permissions TO ishchi_prod_app;
GRANT SELECT, INSERT, UPDATE ON TABLE public.applications_order_application TO ishchi_prod_app;
GRANT SELECT ON TABLE public.auth_group TO ishchi_prod_app;
GRANT SELECT ON TABLE public.auth_group_permissions TO ishchi_prod_app;
GRANT SELECT ON TABLE public.auth_permission TO ishchi_prod_app;
GRANT SELECT, INSERT, UPDATE ON TABLE public.categories_category TO ishchi_prod_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.categories_worker_category TO ishchi_prod_app;
GRANT SELECT, INSERT, UPDATE ON TABLE public.chat_conversation TO ishchi_prod_app;
GRANT SELECT, INSERT, UPDATE ON TABLE public.chat_message TO ishchi_prod_app;
GRANT SELECT, INSERT, UPDATE ON TABLE public.common_mediadeletiontask TO ishchi_prod_app;
GRANT SELECT, INSERT ON TABLE public.django_admin_log TO ishchi_prod_app;
GRANT SELECT ON TABLE public.django_content_type TO ishchi_prod_app;
GRANT SELECT ON TABLE public.django_migrations TO ishchi_prod_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.django_session TO ishchi_prod_app;
GRANT SELECT, INSERT, DELETE ON TABLE public.favorites_order TO ishchi_prod_app;
GRANT SELECT, INSERT, DELETE ON TABLE public.favorites_worker TO ishchi_prod_app;
GRANT SELECT, INSERT, UPDATE ON TABLE public.invitations_order_invitation TO ishchi_prod_app;
GRANT SELECT, INSERT, UPDATE ON TABLE public.notifications_notification TO ishchi_prod_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.orders_order_image TO ishchi_prod_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.orders_service_order TO ishchi_prod_app;
GRANT SELECT, INSERT ON TABLE public.orders_service_order_assigned_workers TO ishchi_prod_app;
GRANT SELECT, INSERT, UPDATE ON TABLE public.profiles_employer TO ishchi_prod_app;
GRANT SELECT, INSERT, UPDATE ON TABLE public.profiles_worker TO ishchi_prod_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.profiles_worker_portfolio TO ishchi_prod_app;
GRANT SELECT, INSERT, UPDATE ON TABLE public.reports_report TO ishchi_prod_app;
GRANT SELECT, INSERT ON TABLE public.reviews_review TO ishchi_prod_app;
GRANT SELECT, INSERT ON TABLE public.token_blacklist_blacklistedtoken TO ishchi_prod_app;
GRANT SELECT, INSERT ON TABLE public.token_blacklist_outstandingtoken TO ishchi_prod_app;
GRANT USAGE, SELECT ON SEQUENCE public.django_admin_log_id_seq TO ishchi_prod_app;
GRANT USAGE, SELECT ON SEQUENCE public.orders_service_order_assigned_workers_id_seq TO ishchi_prod_app;
GRANT USAGE, SELECT ON SEQUENCE public.token_blacklist_blacklistedtoken_id_seq TO ishchi_prod_app;
GRANT USAGE, SELECT ON SEQUENCE public.token_blacklist_outstandingtoken_id_seq TO ishchi_prod_app;
GRANT EXECUTE ON FUNCTION public.fn_enforce_worker_category_limit() TO ishchi_prod_app;
GRANT EXECUTE ON FUNCTION public.fn_purge_deactivated_worker_categories() TO ishchi_prod_app;
GRANT EXECUTE ON FUNCTION public.ishchi_check_hiring(uuid) TO ishchi_prod_app;
GRANT EXECUTE ON FUNCTION public.ishchi_hiring_integrity_event() TO ishchi_prod_app;
GRANT EXECUTE ON FUNCTION public.ishchi_accounts_user_privilege_guard() TO ishchi_prod_app;
GRANT SELECT, INSERT ON public.orders_assignmentevent TO ishchi_prod_app;
GRANT UPDATE(status,started_at,completed_at,cancelled_at,cancellation_reason) ON public.orders_service_order_assigned_workers TO ishchi_prod_app;
GRANT EXECUTE ON FUNCTION public.ishchi_assignment_write_guard(), public.ishchi_direct_recipient_guard() TO ishchi_prod_app;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO ishchi_prod_backup;
GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO ishchi_prod_backup;
COMMIT;
