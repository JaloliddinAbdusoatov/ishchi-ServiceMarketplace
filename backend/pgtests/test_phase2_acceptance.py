"""Additional real PostgreSQL coverage beyond the original 43-case suite."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from django.db import IntegrityError, connections, transaction
from django.utils import timezone

from apps.applications.models import OrderApplication
from apps.common.exceptions import BusinessRuleViolation
from apps.invitations.models import OrderInvitation
from apps.invitations.services import InvitationService
from apps.orders.models import ServiceOrder
from tests.test_direct_service import (
    direct, test_create_visibility, test_direct_chat_reviews, test_pending_terminal,
    test_replay_after_acceptance_returns_original_request,
)

pytestmark = pytest.mark.django_db(transaction=True)


def test_accept_decline_compete(direct, unverified_worker):
    barrier = Barrier(2)

    def respond(action):
        try:
            barrier.wait(timeout=10)
            return action(direct.pk, unverified_worker[1]).status
        except BusinessRuleViolation as exc:
            assert exc.get_codes() == "invalid_invitation_transition"
            return "lost"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(respond, action) for action in (
            InvitationService.accept_invitation, InvitationService.reject_invitation)]
        outcomes = [future.result(timeout=30) for future in futures]
    direct.refresh_from_db()
    assert sorted(outcomes) == sorted([direct.status, "lost"])
    assert (direct.status, direct.order.status, direct.order.assignments.count()) in {
        ("ACCEPTED", "IN_PROGRESS", 1), ("REJECTED", "CLOSED", 0)}


@pytest.mark.parametrize("change", ["capacity", "publish", "recipient", "application", "invitation"])
def test_direct_sql_guards(direct, verified_worker, change):
    worker = verified_worker[1]
    with pytest.raises(IntegrityError) as failure, transaction.atomic():
        if change == "application":
            OrderApplication.objects.create(order=direct.order, worker=worker, proposed_price=10)
        elif change == "invitation":
            OrderInvitation.objects.create(order=direct.order, employer=direct.employer, worker=worker)
        else:
            changes = {"capacity": {"capacity": 2}, "publish": {"status": "PUBLISHED"},
                       "recipient": {"direct_recipient": worker}}
            ServiceOrder.objects.filter(pk=direct.order_id).update(**changes[change])
    assert failure.value.__cause__.sqlstate == "23514"


def test_default_seven_day_expiry(direct, unverified_worker):
    assert abs(direct.expires_at - direct.created_at - timedelta(days=7)) < timedelta(seconds=2)
    OrderInvitation.objects.filter(pk=direct.pk).update(expires_at=timezone.now()-timedelta(days=7))
    with pytest.raises(BusinessRuleViolation) as expired:
        InvitationService.accept_invitation(direct.pk, unverified_worker[1])
    assert expired.value.get_codes() == "invitation_expired"
    direct.refresh_from_db()
    assert (direct.status, direct.order.status, direct.order.assignments.count()) == ("EXPIRED", "CLOSED", 0)
