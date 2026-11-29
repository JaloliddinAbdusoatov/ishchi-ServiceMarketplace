"""Shared visibility predicate for secondary APIs that embed order data."""
from django.db.models import Q
from apps.orders.models import OrderStatus, ServiceOrder


def visible_orders(user):
    qs = ServiceOrder.objects.all()
    public = Q(direct_recipient__isnull=True, status=OrderStatus.PUBLISHED, employer__user__is_active=True,
        employer__user__account_status="ACTIVE", employer__user__is_anonymized=False)
    if not user.is_authenticated:
        return qs.filter(public)
    if user.is_admin_user:
        return qs
    from apps.orders.models import WorkerAssignment
    eligible = WorkerAssignment.objects.filter(worker__user=user).exclude(status="CANCELLED").values("order_id")
    related = (Q(applications__worker__user=user, applications__status="PENDING")
        | Q(invitations__worker__user=user, invitations__status="PENDING"))
    cancelled = WorkerAssignment.objects.filter(worker__user=user, status="CANCELLED").values("order_id")
    return qs.exclude(pk__in=cancelled).filter(public | Q(employer__user=user) | Q(pk__in=eligible) | (
        ~Q(status__in=[OrderStatus.DRAFT, OrderStatus.PAUSED]) & related)).distinct()
