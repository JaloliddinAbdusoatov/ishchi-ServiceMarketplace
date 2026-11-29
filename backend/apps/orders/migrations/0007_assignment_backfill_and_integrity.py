"""Preserve the join table IDs; infer legacy states, never individual timestamps."""
from django.db import migrations


def backfill(apps, schema_editor):
    alias = schema_editor.connection.alias
    Order = apps.get_model("orders", "ServiceOrder")
    Assignment = apps.get_model("orders", "WorkerAssignment")
    Event = apps.get_model("orders", "AssignmentEvent")
    for order in Order.objects.using(alias).order_by("pk").iterator():
        if order.assigned_worker_id:
            Assignment.objects.using(alias).get_or_create(order_id=order.pk, worker_id=order.assigned_worker_id)
        for assignment in Assignment.objects.using(alias).filter(order_id=order.pk).order_by("pk"):
            status = {"COMPLETED": "COMPLETED", "CANCELLED": "CANCELLED", "CLOSED": "CANCELLED"}.get(order.status, "ASSIGNED")
            # Only executes on migration-era rows, under a separately approved maintenance window.
            Assignment.objects.using(alias).filter(pk=assignment.pk).update(status=status, legacy_import=True,
                created_at=None, started_at=None, completed_at=None, cancelled_at=None,
                cancellation_reason="Legacy terminal order; individual history unknown." if status == "CANCELLED" else "")
            Event.objects.using(alias).get_or_create(assignment_id=assignment.pk, from_status="", to_status=status,
                defaults={"reason": "Legacy import inferred from order state; individual timestamps unknown."})


SQL = """
CREATE OR REPLACE FUNCTION ishchi_check_hiring(p_order uuid) RETURNS void AS $$
DECLARE job orders_service_order%ROWTYPE;
BEGIN
    SELECT * INTO job FROM orders_service_order WHERE id = p_order FOR UPDATE;
    IF NOT FOUND THEN RETURN; END IF;
    IF (SELECT COUNT(*) FROM orders_service_order_assigned_workers
        WHERE serviceorder_id=p_order AND status <> 'CANCELLED') > job.capacity THEN
        RAISE EXCEPTION 'Order capacity exceeded' USING ERRCODE='23514';
    END IF;
    IF job.assigned_worker_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM orders_service_order_assigned_workers WHERE serviceorder_id=p_order AND workerprofile_id=job.assigned_worker_id
    ) THEN RAISE EXCEPTION 'Primary hire missing from history' USING ERRCODE='23514'; END IF;
    IF EXISTS (SELECT 1 FROM applications_order_application a WHERE a.order_id=p_order AND a.status='ACCEPTED'
        AND NOT EXISTS (SELECT 1 FROM orders_service_order_assigned_workers h WHERE h.serviceorder_id=p_order AND h.workerprofile_id=a.worker_id))
    OR EXISTS (SELECT 1 FROM invitations_order_invitation i WHERE i.order_id=p_order AND i.status='ACCEPTED'
        AND NOT EXISTS (SELECT 1 FROM orders_service_order_assigned_workers h WHERE h.serviceorder_id=p_order AND h.workerprofile_id=i.worker_id))
    OR EXISTS (SELECT 1 FROM orders_service_order_assigned_workers h WHERE h.serviceorder_id=p_order
        AND NOT EXISTS (SELECT 1 FROM applications_order_application a WHERE a.order_id=p_order AND a.worker_id=h.workerprofile_id AND a.status='ACCEPTED')
        AND NOT EXISTS (SELECT 1 FROM invitations_order_invitation i WHERE i.order_id=p_order AND i.worker_id=h.workerprofile_id AND i.status='ACCEPTED'))
    THEN RAISE EXCEPTION 'Accepted request and assignment history differ' USING ERRCODE='23514'; END IF;
    IF EXISTS (SELECT 1 FROM invitations_order_invitation WHERE order_id=p_order AND employer_id<>job.employer_id)
    THEN RAISE EXCEPTION 'Invitation owner mismatch' USING ERRCODE='23514'; END IF;
    IF job.status IN ('COMPLETED','CANCELLED','CLOSED') AND EXISTS (
        SELECT 1 FROM orders_service_order_assigned_workers WHERE serviceorder_id=p_order AND status IN ('ASSIGNED','IN_PROGRESS')
    ) THEN RAISE EXCEPTION 'Terminal order contains active assignments' USING ERRCODE='23514'; END IF;
    IF job.status='COMPLETED' AND NOT EXISTS (
        SELECT 1 FROM orders_service_order_assigned_workers WHERE serviceorder_id=p_order AND status='COMPLETED'
    ) THEN RAISE EXCEPTION 'Completed order requires completed work' USING ERRCODE='23514'; END IF;
END;
$$ LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp;

CREATE FUNCTION ishchi_assignment_write_guard() RETURNS trigger AS $$
BEGIN
    -- Serialize direct SQL writers too. Membership identity is immutable.
    IF TG_OP = 'UPDATE' THEN
        IF NEW.serviceorder_id <> OLD.serviceorder_id OR NEW.workerprofile_id <> OLD.workerprofile_id THEN
            RAISE EXCEPTION 'Assignment identity is immutable' USING ERRCODE='23514';
        END IF;
        PERFORM 1 FROM orders_service_order WHERE id=NEW.serviceorder_id FOR UPDATE;
        IF NEW.status <> OLD.status AND NOT (
            (OLD.status='ASSIGNED' AND NEW.status IN ('IN_PROGRESS','CANCELLED')) OR
            (OLD.status='IN_PROGRESS' AND NEW.status IN ('COMPLETED','CANCELLED'))
        ) THEN RAISE EXCEPTION 'Invalid assignment transition' USING ERRCODE='23514'; END IF;
    ELSE
        PERFORM 1 FROM orders_service_order WHERE id=NEW.serviceorder_id FOR UPDATE;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp;
CREATE TRIGGER ishchi_assignment_write_guard BEFORE INSERT OR UPDATE
    ON orders_service_order_assigned_workers FOR EACH ROW EXECUTE FUNCTION ishchi_assignment_write_guard();
"""


def install(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(SQL, params=None)


def refuse_rollback(apps, schema_editor):
    # Removing status/history would silently reopen cancellations and lose evidence.
    raise RuntimeError("Assignment lifecycle is forward-only. Restore a separately approved pre-migration backup to a NEW isolated target; never downgrade populated working data.")


class Migration(migrations.Migration):
    dependencies = [("orders", "0006_assignmentevent_workerassignment_cancellation_reason_and_more")]
    operations = [migrations.RunPython(backfill, refuse_rollback), migrations.RunPython(install, refuse_rollback)]
