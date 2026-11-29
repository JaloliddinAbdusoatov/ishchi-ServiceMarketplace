"""Phase 1: actual ephemeral SQLite ORM/API checks; no external cache or database."""
from unittest.mock import patch
import subprocess
import sys
import textwrap

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from apps.applications.services import ApplicationService
from apps.chat.services import ChatService
from apps.common.exceptions import BusinessRuleViolation
from apps.invitations.services import InvitationService
from apps.notifications.models import Notification
from apps.orders.assignments import AssignmentService
from apps.orders.models import AssignmentEvent, ServiceOrder, WorkerAssignment
from apps.orders.services import OrderService
from apps.profiles.models import WorkerProfile
from apps.reviews.services import ReviewService
from tests.conftest import UserFactory

pytestmark = pytest.mark.django_db


def hire(order, employer, worker):
    app = ApplicationService.submit_application(worker, order.pk, "Available", 100)
    ApplicationService.accept_application(app.pk, employer)
    return order.assignments.get(worker=worker)


def extra_worker():
    user = UserFactory()
    return WorkerProfile.objects.create(user=user, full_name=user.full_name)


@pytest.fixture
def hired(employer_pair, unverified_worker, published_order):
    owner, employer = employer_pair
    user, worker = unverified_worker
    assignment = hire(published_order, employer, worker)
    return owner, employer, user, worker, published_order, assignment


def transition(owner, order, assignment, action, reason=""):
    return AssignmentService.transition(order.pk, assignment.pk, owner, action, reason)


def test_hiring_adopts_existing_membership_and_initial_event(hired):
    owner, _, _, worker, order, assignment = hired
    assert order.assigned_workers.through is WorkerAssignment
    assert assignment.status == "ASSIGNED" and assignment.created_at is not None
    assert assignment.history.get().actor == owner
    assert order.assigned_workers.get() == worker
    assert order.assignments.count() == 1


def test_invitation_hires_assignment_without_granting_chat(employer_pair, unverified_worker, published_order):
    _, employer = employer_pair
    user, worker = unverified_worker
    invitation = InvitationService.send_invitation(employer, published_order.pk, worker.pk)
    InvitationService.accept_invitation(invitation.pk, worker)
    assignment = published_order.assignments.get(worker=worker)
    assert assignment.status == "ASSIGNED" and assignment.history.get().actor == user
    with pytest.raises(BusinessRuleViolation):
        ChatService.get_or_create_conversation(user, published_order.pk)


@pytest.mark.parametrize("actions,expected", [(["start"],"IN_PROGRESS"),(["start","complete"],"COMPLETED"),(["cancel"],"CANCELLED"),(["start","cancel"],"CANCELLED")])
def test_allowed_transitions_and_retries_do_not_duplicate(hired, actions, expected):
    owner, _, _, _, order, assignment = hired
    for action in actions:
        transition(owner, order, assignment, action, "Scope changed")
    assignment.refresh_from_db()
    assert assignment.status == expected
    assert assignment.history.count() == 1 + len(actions)
    before = Notification.objects.count()
    with pytest.raises(BusinessRuleViolation):
        transition(owner, order, assignment, actions[-1], "Retry")
    assert Notification.objects.count() == before
    assert assignment.history.count() == 1 + len(actions)
    assert (assignment.started_at is not None) == ("start" in actions)
    assert (assignment.completed_at is not None) == (expected == "COMPLETED")
    assert (assignment.cancelled_at is not None) == (expected == "CANCELLED")


@pytest.mark.parametrize("actor_kind", ["worker", "outsider", "other_employer"])
def test_assignment_permissions_and_cross_order_isolation(hired, auth_client, actor_kind, active_category):
    owner, _, user, _, order, assignment = hired
    actor = user if actor_kind == "worker" else UserFactory(has_employer_role=actor_kind == "other_employer")
    client = auth_client(actor)
    url = f"/api/v1/orders/{order.pk}/assignments/"
    assert client.get(url).status_code == (200 if actor_kind == "worker" else 403)
    assert client.post(url+f"{assignment.pk}/transition/", {"action":"start"}, format="json").status_code == 403
    other = ServiceOrder.objects.create(employer=order.employer, category=active_category, title="Other", budget=100, location="T")
    assert auth_client(owner).post(f"/api/v1/orders/{other.pk}/assignments/{assignment.pk}/transition/", {"action":"start"}, format="json").status_code == 404
    assignment.refresh_from_db()
    assert assignment.status == "ASSIGNED"


def test_mixed_states_replacement_and_history(employer_pair, published_order, unverified_worker):
    owner, employer = employer_pair
    _, worker = unverified_worker
    published_order.capacity = 3
    published_order.save()
    a, b, c = [hire(published_order, employer, w) for w in (worker, extra_worker(), extra_worker())]
    for assignment in (a, b):
        transition(owner, published_order, assignment, "start")
    transition(owner, published_order, a, "complete")
    transition(owner, published_order, c, "cancel", "No longer needed")
    a.refresh_from_db(); b.refresh_from_db(); c.refresh_from_db(); published_order.refresh_from_db()
    assert [a.status,b.status,c.status] == ["COMPLETED","IN_PROGRESS","CANCELLED"]
    assert published_order.status == "PUBLISHED" and published_order.hired_worker_count == 2
    assert published_order.assigned_workers.count() == 3
    replacement = hire(published_order, employer, extra_worker())
    published_order.refresh_from_db()
    assert published_order.status == "IN_PROGRESS" and published_order.hired_worker_count == 3
    assert published_order.assignments.count() == 4
    assert published_order.assigned_worker_id == worker.pk
    transition(owner, published_order, b, "complete")
    published_order.refresh_from_db()
    assert published_order.status != "COMPLETED"
    transition(owner, published_order, replacement, "start")
    transition(owner, published_order, replacement, "complete")
    published_order.refresh_from_db(); employer.refresh_from_db()
    assert published_order.status == "COMPLETED" and employer.completed_orders_count == 1
    worker.refresh_from_db()
    assert worker.completed_orders_count == 1


def test_cancel_reason_duplicate_and_database_unique(hired, auth_client):
    owner, employer, _, worker, order, assignment = hired
    url=f"/api/v1/orders/{order.pk}/assignments/{assignment.pk}/transition/"
    assert auth_client(owner).post(url,{"action":"cancel","reason":"  "},format="json").status_code == 400
    transition(owner, order, assignment, "cancel", "Different worker needed")
    order.refresh_from_db()
    with pytest.raises(BusinessRuleViolation):
        OrderService.assign_worker_locked(order, worker)
    with pytest.raises(IntegrityError), transaction.atomic():
        WorkerAssignment.objects.create(order=order, worker=worker)
    assert order.assignments.count() == 1


@pytest.mark.parametrize("action", ["cancel_order", "close_order"])
def test_parent_terminal_reconciles_active_preserves_completed(employer_pair, published_order, unverified_worker, action):
    owner, employer = employer_pair
    _, worker = unverified_worker
    published_order.capacity=2; published_order.save()
    a=hire(published_order,employer,worker); b=hire(published_order,employer,extra_worker())
    transition(owner,published_order,a,"start"); transition(owner,published_order,a,"complete")
    getattr(OrderService,action)(published_order.pk,employer)
    a.refresh_from_db();b.refresh_from_db()
    assert a.status == "COMPLETED" and b.status == "CANCELLED"
    assert published_order.assignments.count() == 2
    assert ReviewService.create_review(owner,published_order.pk,5,reviewee_id=worker.user_id)


def test_parent_completion_ambiguous_conflict_then_explicit_completion(employer_pair, published_order, unverified_worker):
    owner, employer=employer_pair
    published_order.capacity=3;published_order.save()
    a=hire(published_order,employer,unverified_worker[1]); b=hire(published_order,employer,extra_worker())
    with pytest.raises(BusinessRuleViolation) as error:
        OrderService.complete_order(published_order.pk,employer)
    assert error.value.get_codes() == "individual_completion_required"
    for assignment in (a,b):
        transition(owner,published_order,assignment,"start"); transition(owner,published_order,assignment,"complete")
    published_order.refresh_from_db()
    assert published_order.status == "PUBLISHED"  # One unfilled slot remains.
    OrderService.complete_order(published_order.pk,employer)
    published_order.refresh_from_db()
    assert published_order.status == "COMPLETED"


def test_review_eligibility_before_parent_completion_and_uniqueness(employer_pair,published_order,unverified_worker):
    owner,employer=employer_pair; user,worker=unverified_worker
    published_order.capacity=2;published_order.save()
    a=hire(published_order,employer,worker)
    b=hire(published_order,employer,extra_worker())
    transition(owner,published_order,a,"start");transition(owner,published_order,a,"complete")
    assert ReviewService.create_review(user,published_order.pk,5)
    assert ReviewService.create_review(owner,published_order.pk,5,reviewee_id=user.pk)
    with pytest.raises(BusinessRuleViolation):
        ReviewService.create_review(user,published_order.pk,5)
    with pytest.raises(BusinessRuleViolation):
        ReviewService.create_review(owner,published_order.pk,5,reviewee_id=b.worker.user_id)
    transition(owner,published_order,b,"cancel","Cancelled")
    with pytest.raises(BusinessRuleViolation):
        ReviewService.create_review(b.worker.user,published_order.pk,5)


def test_chat_attachment_and_private_order_media_revoke_only_cancelled_worker(employer_pair,published_order,unverified_worker,auth_client,tmp_path,settings):
    settings.MEDIA_ROOT=str(tmp_path)
    owner,employer=employer_pair;user,worker=unverified_worker
    published_order.capacity=2;published_order.save()
    a=hire(published_order,employer,worker); other=extra_worker();b=hire(published_order,employer,other)
    conv,_=ChatService.get_or_create_conversation(user,published_order.pk)
    other_conv,_=ChatService.get_or_create_conversation(other.user,published_order.pk)
    message=ChatService.send_message(conv,owner,attachment=SimpleUploadedFile("note.txt",b"private",content_type="text/plain"))
    from apps.orders.models import OrderImage
    image=OrderImage.objects.create(order=published_order,image=SimpleUploadedFile("old.png",b"private-image"))
    from django.urls import reverse
    attachment=reverse("api-v1:chat-attachment",kwargs={"message_id":message.pk})
    # Use a paused order so media is private even while a cancelled slot reopens.
    transition(owner,published_order,a,"cancel","Released")
    OrderService.pause_order(published_order.pk,employer)
    assert auth_client(user).get(attachment).status_code == 403
    assert auth_client(extra_worker().user).get(attachment).status_code == 403
    assert auth_client(owner).get(attachment).status_code == 403  # Former conversation is inaccessible to both.
    assert auth_client(user).get("/api/v1/chat/conversations/").data["count"] == 0
    assert auth_client(other.user).get(f"/api/v1/chat/conversations/{other_conv.pk}/messages/").status_code == 200
    media=f"/api/v1/orders/{published_order.pk}/images/{image.pk}/content/"
    assert auth_client(user).get(media).status_code == 404
    assert auth_client(other.user).get(media).status_code == 200
    assert auth_client(user).get("/api/v1/orders/assignments/mine/").data["results"][0]["status"] == "CANCELLED"
    assert auth_client(user).get("/api/v1/orders/?assigned_to_me=true").data["count"] == 0
    assert auth_client(other.user).get("/api/v1/orders/?assigned_to_me=true").data["count"] == 1
    assert ChatService.get_or_create_conversation(owner,published_order.pk)[0].worker_id == other.pk


def test_transition_audit_failure_rolls_back_every_change(hired):
    owner,_,_,_,order,assignment=hired
    count=Notification.objects.count()
    with patch.object(AssignmentEvent.objects,"create",side_effect=RuntimeError("audit unavailable")):
        with pytest.raises(RuntimeError): transition(owner,order,assignment,"start")
    assignment.refresh_from_db()
    assert assignment.status == "ASSIGNED" and assignment.started_at is None
    assert Notification.objects.count() == count


@pytest.mark.parametrize("state,action",[("ASSIGNED","complete"),("IN_PROGRESS","start"),
    ("COMPLETED","start"),("COMPLETED","complete"),("COMPLETED","cancel"),
    ("CANCELLED","start"),("CANCELLED","complete"),("CANCELLED","cancel")])
def test_invalid_and_terminal_assignment_transitions(hired,state,action):
    owner,_,_,_,order,assignment=hired
    # Leave unfilled capacity so terminal assignment checks are independent of parent terminal checks.
    order.capacity=2; order.save(update_fields=["capacity"])
    if state in ("IN_PROGRESS","COMPLETED"):
        transition(owner,order,assignment,"start")
    if state=="COMPLETED": transition(owner,order,assignment,"complete")
    if state=="CANCELLED": transition(owner,order,assignment,"cancel","Cancelled")
    count=assignment.history.count()
    with pytest.raises(BusinessRuleViolation) as error:
        transition(owner,order,assignment,action,"Retry")
    assert error.value.get_codes()=="invalid_assignment_transition"
    assignment.refresh_from_db()
    assert assignment.status==state and assignment.history.count()==count


def test_worker_sees_only_own_history(hired,auth_client):
    owner,employer,user,worker,order,assignment=hired
    order.capacity=2;order.status="PUBLISHED";order.save(update_fields=["capacity","status"])
    other=hire(order,employer,extra_worker())
    data=auth_client(user).get(f"/api/v1/orders/{order.pk}/assignments/").data["data"]
    assert [row["id"] for row in data]==[assignment.pk]
    assert len(auth_client(owner).get(f"/api/v1/orders/{order.pk}/assignments/").data["data"])==2
    assert auth_client(user).get("/api/v1/orders/assignments/mine/").data["count"]==1


def test_admin_moderation_cancels_assignments_with_actor(hired,auth_client,admin_user):
    owner,_,_,_,order,assignment=hired
    response=auth_client(admin_user).post(f"/api/v1/admin/orders/{order.pk}/moderate/",{"action":"CANCEL"},format="json")
    assert response.status_code==200, response.data
    assignment.refresh_from_db()
    assert assignment.status=="CANCELLED"
    assert assignment.history.get(to_status="CANCELLED").actor==admin_user


def test_completed_work_keeps_authorized_chat_attachment(hired,auth_client,settings,tmp_path):
    settings.MEDIA_ROOT=str(tmp_path)
    owner,_,user,_,order,assignment=hired
    conversation,_=ChatService.get_or_create_conversation(user,order.pk)
    message=ChatService.send_message(conversation,owner,attachment=SimpleUploadedFile("result.txt",b"result",content_type="text/plain"))
    transition(owner,order,assignment,"start");transition(owner,order,assignment,"complete")
    assert auth_client(user).get(f"/api/v1/chat/messages/{message.pk}/attachment/").status_code==200
    assert auth_client(owner).get(f"/api/v1/chat/messages/{message.pk}/attachment/").status_code==200


def test_migration_preflight_rejects_bad_capacity_without_mutation(hired):
    from importlib import import_module
    from django.apps import apps
    from django.db import connection
    owner,employer,_,_,order,_=hired
    order.capacity=2;order.status="PUBLISHED";order.save(update_fields=["capacity","status"])
    hire(order,employer,extra_worker())
    ServiceOrder.objects.filter(pk=order.pk).update(capacity=1)
    before=list(order.assignments.values())
    migration=import_module("apps.orders.migrations.0005_adopt_team_membership")
    with pytest.raises(RuntimeError,match="exceeds capacity"):
        migration.preflight(apps,connection.schema_editor())
    assert list(order.assignments.values())==before


def test_hard_deletion_cannot_cascade_away_assignment_history(hired):
    from django.db.models.deletion import ProtectedError
    _,_,_,worker,order,assignment=hired
    with pytest.raises(ProtectedError): worker.delete()
    with pytest.raises(ProtectedError): order.delete()
    assert WorkerAssignment.objects.filter(pk=assignment.pk).exists()
    assert assignment.history.count()==1


@pytest.mark.parametrize("paused",[False,True])
def test_capacity_edit_and_republication_reconcile_parent(employer_pair,unverified_worker,published_order,paused):
    _,employer=employer_pair
    published_order.capacity=3;published_order.save(update_fields=["capacity"])
    hire(published_order,employer,unverified_worker[1])
    if paused: OrderService.pause_order(published_order.pk,employer)
    updated=OrderService.update_order(published_order.pk,employer,{"capacity":1})
    assert updated.status == ("PAUSED" if paused else "IN_PROGRESS")
    if paused:
        updated=OrderService.publish_order(published_order.pk,employer)
        assert updated.status=="IN_PROGRESS"


def test_legacy_demo_fixture_tool_keeps_authoritative_memberships(settings):
    # Test fixtures only, in pytest's disposable in-memory DB. Never run this on working data.
    from django.core.management import call_command
    from io import StringIO
    settings.DEBUG=True; settings.LOCAL_DEVELOPMENT=True
    output=StringIO()
    call_command("seed_demo",stdout=output)
    for order in ServiceOrder.objects.exclude(assigned_worker=None):
        assignment=order.assignments.get(worker_id=order.assigned_worker_id)
        assert assignment.status==("COMPLETED" if order.status=="COMPLETED" else "IN_PROGRESS")
        assert assignment.history.count()==1
    count=WorkerAssignment.objects.count()
    assert count>0
    call_command("seed_demo",stdout=output)
    assert WorkerAssignment.objects.count()==count


def test_legacy_backfill_in_separate_in_memory_database():
    """Real migration executor, old schema/data -> new schema; no persistent database."""
    code = textwrap.dedent('''
        import os
        os.environ['DJANGO_SETTINGS_MODULE']='config.settings.testing'
        import django
        django.setup()
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        assert connection.vendor=='sqlite' and connection.settings_dict['NAME']==':memory:'
        executor=MigrationExecutor(connection)
        executor.migrate([('orders','0004_postgres_hiring_integrity')])
        apps=executor.loader.project_state([('orders','0004_postgres_hiring_integrity')]).apps
        User=apps.get_model('accounts','User')
        Employer=apps.get_model('profiles','EmployerProfile')
        Worker=apps.get_model('profiles','WorkerProfile')
        Category=apps.get_model('categories','Category')
        Order=apps.get_model('orders','ServiceOrder')
        owner=User.objects.create(phone_number='+998900000001')
        employer=Employer.objects.create(user=owner,full_name='Owner')
        worker=Worker.objects.create(user=User.objects.create(phone_number='+998900000002'),full_name='Worker')
        category=Category.objects.create(name='Category',slug='category')
        ids={}
        for status in ['PUBLISHED','IN_PROGRESS','COMPLETED','CANCELLED','CLOSED']:
            order=Order.objects.create(employer=employer,category=category,title=status,budget=100,location='T',status=status,assigned_worker=worker)
            order.assigned_workers.add(worker)
            membership=order.assigned_workers.through.objects.get(serviceorder_id=order.pk)
            ids[status]=(order.pk,membership.pk)
        executor=MigrationExecutor(connection)
        latest=executor.loader.graph.leaf_nodes()
        executor.migrate(latest)
        apps=executor.loader.project_state(latest).apps
        Assignment=apps.get_model('orders','WorkerAssignment')
        Event=apps.get_model('orders','AssignmentEvent')
        assert Assignment.objects.count()==5 and Event.objects.count()==5
        for status,(order_id,membership_id) in ids.items():
            a=Assignment.objects.get(pk=membership_id)
            assert a.order_id==order_id and a.worker_id==worker.pk and a.legacy_import
            assert a.status==({'COMPLETED':'COMPLETED','CANCELLED':'CANCELLED','CLOSED':'CANCELLED'}.get(status,'ASSIGNED'))
            assert a.created_at is None and a.started_at is None and a.completed_at is None and a.cancelled_at is None
        assert MigrationExecutor(connection).migration_plan(latest)==[]
        # Downgrades must stop before dropping history/status columns.
        try:
            MigrationExecutor(connection).migrate([('orders','0006_assignmentevent_workerassignment_cancellation_reason_and_more')])
        except RuntimeError:
            pass
        else:
            raise AssertionError('Unsafe downgrade was allowed')
        assert Assignment.objects.count()==5 and Event.objects.count()==5
        print('BACKFILL_PRESERVATION_PASS')
    ''')
    result=subprocess.run([sys.executable,'-c',code],capture_output=True,text=True,timeout=45)
    assert result.returncode==0, result.stdout+result.stderr
    assert 'BACKFILL_PRESERVATION_PASS' in result.stdout
