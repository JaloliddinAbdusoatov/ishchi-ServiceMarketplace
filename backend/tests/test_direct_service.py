from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from apps.chat.services import ChatService
from apps.common.exceptions import BusinessRuleViolation
from apps.invitations.services import InvitationService
from apps.notifications.models import Notification
from apps.orders.assignments import AssignmentService
from apps.reviews.services import ReviewService

pytestmark = pytest.mark.django_db


@pytest.fixture
def direct(employer_pair, unverified_worker, active_category):
    return InvitationService.request_service(employer_pair[1], unverified_worker[1].pk, {
        "title": "Private repair", "description": "Private description", "category": active_category,
        "budget": 100, "location": "Toshkent"})


def test_create_visibility(api_client, employer_pair, unverified_worker, verified_worker, active_category, published_order):
    owner, employer = employer_pair
    user, worker = unverified_worker
    api_client.force_authenticate(owner)
    url = f"/api/v1/invitations/direct/{worker.pk}/"
    data = {"title": "Private repair", "description": "Test", "category": active_category.pk,
            "budget": 100, "location": "Town"}
    res = api_client.post(url, data)
    assert res.status_code == 201, res.data
    invitation = res.data["data"]
    assert invitation["is_direct"]
    assert api_client.post(url, data).status_code == 409
    detail = f"/api/v1/orders/{invitation['order']}/"
    assert api_client.post(detail + "publish/").status_code == 409
    assert Notification.objects.filter(recipient=user).count() == 1
    api_client.force_authenticate(verified_worker[0])
    assert api_client.get(detail).status_code == 404
    assert api_client.post(url, data).status_code == 403
    api_client.force_authenticate(None)
    ids = [row["id"] for row in api_client.get("/api/v1/orders/").data["results"]]
    assert invitation["order"] not in ids and str(published_order.pk) in ids
    api_client.force_authenticate(user)
    assert api_client.get(detail).status_code == 200


@pytest.mark.parametrize("action,parent,state", [("reject","CLOSED","REJECTED"),("cancel","CANCELLED","CANCELLED"),("expire","CLOSED","EXPIRED")])
def test_pending_terminal(direct, employer_pair, unverified_worker, action, parent, state):
    worker = unverified_worker[1]
    if action == "expire":
        direct.expires_at = timezone.now()
        direct.save()
        with pytest.raises(BusinessRuleViolation):
            InvitationService.accept_invitation(direct.pk, worker)
    elif action == "reject":
        InvitationService.reject_invitation(direct.pk, worker)
    else:
        InvitationService.cancel_invitation(direct.pk, employer_pair[1])
    direct.refresh_from_db()
    assert (direct.status, direct.order.status) == (state, parent)
    assert not direct.order.assignments.exists()


@pytest.mark.parametrize("terminal", ["complete", "cancel"])
def test_direct_chat_reviews(direct, terminal, unverified_worker, verified_worker, employer_pair, api_client, tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    user, worker = unverified_worker
    owner, _ = employer_pair
    order = direct.order
    with pytest.raises(BusinessRuleViolation):
        ChatService.get_or_create_conversation(user, order.pk)
    with pytest.raises(BusinessRuleViolation):
        InvitationService.accept_invitation(direct.pk, verified_worker[1])
    worker.is_available = False
    worker.save()
    with pytest.raises(BusinessRuleViolation):
        InvitationService.accept_invitation(direct.pk, worker)
    worker.is_available = True
    worker.save()
    InvitationService.accept_invitation(direct.pk, worker)
    count = Notification.objects.count()
    with pytest.raises(BusinessRuleViolation):
        InvitationService.accept_invitation(direct.pk, worker)
    assert Notification.objects.count() == count
    assignment = order.assignments.get()
    conversation, _ = ChatService.get_or_create_conversation(user, order.pk)
    message = ChatService.send_message(conversation, owner, attachment=SimpleUploadedFile("scope.txt", b"private"))
    file_url = f"/api/v1/chat/messages/{message.pk}/attachment/"
    api_client.force_authenticate(verified_worker[0])
    assert api_client.get(file_url).status_code in (403, 404)
    with pytest.raises(BusinessRuleViolation):
        ReviewService.create_review(user, order.pk, 5)
    AssignmentService.transition(order.pk, assignment.pk, owner, "start")
    AssignmentService.transition(order.pk, assignment.pk, owner, terminal, "Test reason")
    order.refresh_from_db()
    api_client.force_authenticate(user)
    if terminal == "complete":
        assert order.status == "COMPLETED"
        assert api_client.get(file_url).status_code == 200
        ReviewService.create_review(user, order.pk, 5)
        api_client.force_authenticate(None)
        assert not api_client.get("/api/v1/reviews/").data["results"]
    else:
        assert order.status == "CANCELLED"
        assert api_client.get(file_url).status_code == 403



def test_replay_after_acceptance_returns_original_request(api_client, employer_pair, unverified_worker, active_category):
    owner, _ = employer_pair
    user, worker = unverified_worker
    api_client.force_authenticate(owner)
    payload = {"title": "Repair", "description": "Private", "budget": 100, "location": "Town",
               "category": str(active_category.pk), "request_id": str(uuid4())}
    url = f"/api/v1/invitations/direct/{worker.pk}/"
    first = api_client.post(url, payload).data["data"]
    InvitationService.accept_invitation(first["id"], worker)
    before = Notification.objects.count()
    replay = api_client.post(url, payload)
    assert replay.data["data"]["id"] == first["id"]
    assert replay.data["data"]["status"] == "ACCEPTED"
    assert Notification.objects.count() == before
    assert api_client.post(url, {**payload, "budget": 101}).status_code == 409
