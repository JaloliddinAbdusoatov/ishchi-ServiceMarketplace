"""All membership writes serialize on the parent order (after account locks for hiring)."""
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone
from apps.common.exceptions import BusinessRuleViolation, ConflictError, ForbiddenActionError
from apps.orders.models import AssignmentEvent, AssignmentStatus, OrderStatus, ServiceOrder, WorkerAssignment
from apps.profiles.models import EmployerProfile, WorkerProfile
from apps.notifications.models import NotificationEventType
from apps.notifications.services import NotificationService


class AssignmentService:
    ACTIVE = [AssignmentStatus.ASSIGNED, AssignmentStatus.IN_PROGRESS]
    TRANSITIONS = {
        "start": (AssignmentStatus.ASSIGNED, AssignmentStatus.IN_PROGRESS),
        "complete": (AssignmentStatus.IN_PROGRESS, AssignmentStatus.COMPLETED),
        "cancel": (ACTIVE, AssignmentStatus.CANCELLED),
    }

    @classmethod
    def hire_locked(cls, order, worker, actor=None):
        # Parent lock is held by the application/invitation service.
        if order.assignments.filter(worker=worker).exists():
            raise ConflictError("A historical assignment already exists for this worker.", code="worker_already_assigned")
        with transaction.atomic():
            try:
                with transaction.atomic():
                    assignment = WorkerAssignment.objects.create(order=order, worker=worker)
            except IntegrityError as exc:
                raise ConflictError("Worker is already assigned.", code="worker_already_assigned") from exc
            # Audit failures must propagate and roll back hiring; do not label them as duplicates.
            AssignmentEvent.objects.create(assignment=assignment, actor=actor or order.employer.user,
                to_status=AssignmentStatus.ASSIGNED)
        return assignment

    @classmethod
    def change_locked(cls, assignment, action, actor, reason=""):
        source, target = cls.TRANSITIONS[action]
        sources = source if isinstance(source, list) else [source]
        if assignment.status not in sources:
            raise ConflictError("Assignment transition is not allowed.", code="invalid_assignment_transition")
        if action == "cancel" and not reason.strip():
            raise BusinessRuleViolation("Cancellation reason is required.", code="cancellation_reason_required")
        previous = assignment.status
        assignment.status = target
        now = timezone.now()
        if action == "start":
            assignment.started_at = now
        elif action == "complete":
            assignment.completed_at = now
            WorkerProfile.objects.filter(pk=assignment.worker_id).update(completed_orders_count=F("completed_orders_count") + 1)
        else:
            assignment.cancelled_at = now
            assignment.cancellation_reason = reason.strip()
        assignment.save(update_fields=["status", "started_at", "completed_at", "cancelled_at", "cancellation_reason"])
        AssignmentEvent.objects.create(assignment=assignment, actor=actor,
            from_status=previous, to_status=target, reason=reason.strip())
        NotificationService.notify(recipient=assignment.worker.user,
            event_type=NotificationEventType.ORDER_STATUS_CHANGED,
            title="Assignment status changed", message="Assignment status changed",
            data={"order_id": str(assignment.order_id), "assignment_id": assignment.pk,
                  "assignment_status": target, "order_title": assignment.order.title})
        return assignment

    @classmethod
    def reconcile_locked(cls, order):
        """Completion consumes capacity; cancellation releases it. PAUSED remains paused."""
        if order.status in (OrderStatus.COMPLETED, OrderStatus.CANCELLED, OrderStatus.CLOSED):
            return
        occupied = order.assignments.exclude(status=AssignmentStatus.CANCELLED).count()
        completed = order.assignments.filter(status=AssignmentStatus.COMPLETED).count()
        if occupied >= order.capacity and completed == occupied:
            cls.finish_order_locked(order)
        elif order.direct_recipient_id and occupied == 0:
            order.status = OrderStatus.CANCELLED
            order.save(update_fields=["status", "updated_at"])
        elif order.status != OrderStatus.PAUSED:
            order.status = OrderStatus.PUBLISHED if occupied < order.capacity else OrderStatus.IN_PROGRESS
            order.save(update_fields=["status", "updated_at"])

    @classmethod
    def finish_order_locked(cls, order):
        from apps.orders.services import OrderService
        order.status, order.completed_at = OrderStatus.COMPLETED, timezone.now()
        order.save(update_fields=["status", "completed_at", "updated_at"])
        EmployerProfile.objects.filter(pk=order.employer_id).update(completed_orders_count=F("completed_orders_count") + 1)
        OrderService._reject_pending_requests(order, "Order completed.", OrderStatus.COMPLETED)

    @classmethod
    @transaction.atomic
    def transition(cls, order_id, assignment_id, actor, action, reason=""):
        if action not in cls.TRANSITIONS:
            raise BusinessRuleViolation("Unknown assignment action.", code="invalid_assignment_transition")
        if len(reason) > 500:
            raise BusinessRuleViolation("Cancellation reason is too long.", code="invalid_reason")
        order = ServiceOrder.objects.select_for_update(of=("self",)).select_related("employer__user").filter(pk=order_id).first()
        if not order:
            raise BusinessRuleViolation("Order not found.", code="order_not_found", status_code=404)
        if order.employer.user_id != actor.pk:
            raise ForbiddenActionError("Only the employer can change assignments.")
        assignment = order.assignments.select_for_update(of=("self",)).select_related("worker__user", "order").filter(pk=assignment_id).first()
        if not assignment:
            raise BusinessRuleViolation("Assignment not found.", code="assignment_not_found", status_code=404)
        if order.status in (OrderStatus.COMPLETED, OrderStatus.CANCELLED, OrderStatus.CLOSED):
            raise ConflictError("Order is terminal.", code="order_terminal")
        if order.status == OrderStatus.DRAFT:
            raise ConflictError("Publish the order before changing assignments.", code="invalid_status_transition")
        cls.change_locked(assignment, action, actor, reason)
        cls.reconcile_locked(order)
        return assignment

    @classmethod
    def cancel_active_locked(cls, order, reason, actor=None):
        for assignment in order.assignments.select_for_update(of=("self",)).select_related("worker__user", "order").filter(status__in=cls.ACTIVE).order_by("pk"):
            cls.change_locked(assignment, "cancel", actor or order.employer.user, reason)
