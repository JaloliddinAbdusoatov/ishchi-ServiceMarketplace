"""Disposable PostgreSQL only, via the approved integration launcher."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import pytest
from django.db import connections, transaction, IntegrityError
from apps.common.exceptions import BusinessRuleViolation
from apps.invitations.services import InvitationService
from apps.orders.models import WorkerAssignment

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def direct(employer_pair, unverified_worker, active_category):
    return InvitationService.request_service(employer_pair[1], unverified_worker[1].pk, {
        "category": active_category, "title": "Disposable direct request",
        "description": "Private", "location": "Town", "budget": 10})


def test_accept_cancel_race(direct, employer_pair, unverified_worker):
    barrier = Barrier(2)
    def run(action, participant):
        connections.close_all()
        try:
            barrier.wait(timeout=10)
            action(direct.pk, participant)
            return True
        except BusinessRuleViolation as exc:
            assert exc.get_codes() == "invalid_invitation_transition"
            return False
        finally:
            connections.close_all()
    with ThreadPoolExecutor(2) as pool:
        accept = pool.submit(run, InvitationService.accept_invitation, unverified_worker[1])
        cancel = pool.submit(run, InvitationService.cancel_invitation, employer_pair[1])
        assert sorted([accept.result(timeout=30), cancel.result(timeout=30)]) == [False, True]
    direct.refresh_from_db()
    assert (direct.status, direct.order.status, direct.order.assignments.count()) in {
        ("ACCEPTED", "IN_PROGRESS", 1), ("CANCELLED", "CANCELLED", 0)}


def test_database_rejects_wrong_direct_recipient(direct, verified_worker):
    with pytest.raises(IntegrityError) as failure, transaction.atomic():
        WorkerAssignment.objects.create(order=direct.order, worker=verified_worker[1])
    assert failure.value.__cause__.sqlstate == "23514"

