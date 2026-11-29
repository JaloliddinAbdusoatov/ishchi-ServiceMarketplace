-- PROPOSAL ONLY. Separate owner authorization: exact local DB, role, operations and window.
-- Run AFTER migrations 0005-0008, through the existing migrator SET ROLE owner session.
-- This file neither creates roles nor changes ownership/expiry/default privileges.
-- Never replay the old full initial ownership-transfer scripts after this upgrade.
BEGIN;
SET LOCAL lock_timeout='5s';
DO $guard$
BEGIN
 IF current_database()<>'ishchi_marketplace_local' OR current_user<>'ishchi_local_owner'
    OR session_user<>'ishchi_local_migrator' THEN
    RAISE EXCEPTION 'Wrong operator/target';
 END IF;
 IF NOT EXISTS (SELECT 1 FROM django_migrations WHERE app='orders' AND name='0008_workerassignment_assignment_required_times') THEN
    RAISE EXCEPTION 'Assignment migration is not complete';
 END IF;
 IF (SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid='public.orders_assignmentevent'::regclass)<>'ishchi_local_owner'
    OR (SELECT pg_get_userbyid(proowner) FROM pg_proc WHERE oid='public.ishchi_assignment_write_guard()'::regprocedure)<>'ishchi_local_owner' THEN
    RAISE EXCEPTION 'New object owner mismatch';
 END IF;
END;
$guard$;
REVOKE ALL ON public.orders_assignmentevent FROM PUBLIC,ishchi_local_app;
GRANT SELECT,INSERT ON public.orders_assignmentevent TO ishchi_local_app;
-- Keep membership history. No runtime DELETE, TRUNCATE, identity change or legacy flag editing.
REVOKE ALL ON public.orders_service_order_assigned_workers FROM PUBLIC,ishchi_local_app;
GRANT SELECT,INSERT ON public.orders_service_order_assigned_workers TO ishchi_local_app;
GRANT UPDATE(status,started_at,completed_at,cancelled_at,cancellation_reason)
 ON public.orders_service_order_assigned_workers TO ishchi_local_app;
GRANT USAGE,SELECT ON SEQUENCE public.orders_service_order_assigned_workers_id_seq TO ishchi_local_app;
REVOKE ALL ON FUNCTION public.ishchi_assignment_write_guard() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.ishchi_assignment_write_guard() TO ishchi_local_app;
COMMIT;
