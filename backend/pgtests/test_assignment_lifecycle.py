"""RUN ONLY via the existing exact-target authorized disposable PG harness.

Independent connections; SQLite cannot establish the locking guarantees here.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from threading import Event
import time
import pytest
from django.db import connections, connection, transaction, IntegrityError
from apps.applications.services import ApplicationService
from apps.applications.models import OrderApplication
from apps.common.exceptions import BusinessRuleViolation
from apps.orders.assignments import AssignmentService
from apps.orders.models import WorkerAssignment
from apps.orders.services import OrderService
from apps.profiles.models import WorkerProfile
from tests.conftest import UserFactory

pytestmark = pytest.mark.django_db(transaction=True)


def race(*actions):
    barrier=Barrier(len(actions))
    def execute(action):
        connections.close_all()
        try:
            barrier.wait(timeout=10)
            action()
            return "success"
        except BusinessRuleViolation as error:
            assert error.get_codes() in {"order_terminal", "invalid_assignment_transition", "order_already_assigned",
                "worker_already_assigned", "invalid_application_transition", "invalid_status_transition"}
            return "rejected"
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        futures=[pool.submit(execute, action) for action in actions]
        return [future.result(timeout=30) for future in futures]


def hire(order, employer, worker):
    app=ApplicationService.submit_application(worker,order.pk,"Available",100)
    ApplicationService.accept_application(app.pk,employer)
    return order.assignments.get(worker=worker)


@pytest.mark.parametrize("other_action",["cancel", "complete"])
def test_concurrent_complete_or_cancel_serializes(employer_pair,unverified_worker,published_order,other_action):
    owner,employer=employer_pair
    assignment=hire(published_order,employer,unverified_worker[1])
    AssignmentService.transition(published_order.pk,assignment.pk,owner,"start")
    results=race(lambda:AssignmentService.transition(published_order.pk,assignment.pk,owner,"complete"),
        lambda:AssignmentService.transition(published_order.pk,assignment.pk,owner,other_action,"Cancelled"))
    assert sorted(results)==["rejected","success"]
    assignment.refresh_from_db();published_order.refresh_from_db()
    assert assignment.status in {"COMPLETED","CANCELLED"}
    assert assignment.history.count()==3
    assert not published_order.assignments.filter(status__in=["ASSIGNED","IN_PROGRESS"]).exists()


def test_concurrent_parent_close_and_assignment_completion(employer_pair,unverified_worker,published_order):
    owner,employer=employer_pair
    assignment=hire(published_order,employer,unverified_worker[1])
    AssignmentService.transition(published_order.pk,assignment.pk,owner,"start")
    results=race(lambda:OrderService.close_order(published_order.pk,employer),
        lambda:AssignmentService.transition(published_order.pk,assignment.pk,owner,"complete"))
    assert sorted(results)==["rejected","success"]
    published_order.refresh_from_db();assignment.refresh_from_db()
    assert (published_order.status,assignment.status) in {("CLOSED","CANCELLED"),("COMPLETED","COMPLETED")}


def test_cancellation_and_replacement_never_exceed_capacity(employer_pair,unverified_worker,published_order):
    owner,employer=employer_pair
    assignment=hire(published_order,employer,unverified_worker[1])
    user=UserFactory();worker=WorkerProfile.objects.create(user=user,full_name="Replacement")
    candidate=OrderApplication.objects.create(order=published_order,worker=worker,cover_message="Available",proposed_price=100)
    results=race(lambda:AssignmentService.transition(published_order.pk,assignment.pk,owner,"cancel","Replacement"),
        lambda:ApplicationService.accept_application(candidate.pk,employer))
    assert results[0]=="success"
    assert published_order.assignments.exclude(status="CANCELLED").count()<=1
    assert published_order.assignments.filter(pk=assignment.pk,status="CANCELLED").exists()


def test_direct_sql_capacity_and_terminal_immutability(employer_pair,unverified_worker,published_order):
    owner,employer=employer_pair
    assignment=hire(published_order,employer,unverified_worker[1])
    user=UserFactory();worker=WorkerProfile.objects.create(user=user,full_name="Second")
    with pytest.raises(IntegrityError) as failure:
        with transaction.atomic():
            OrderApplication.objects.create(order=published_order,worker=worker,proposed_price=100,status="ACCEPTED")
            WorkerAssignment.objects.create(order=published_order,worker=worker)
            with connection.cursor() as cursor: cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert failure.value.__cause__.sqlstate=="23514"
    AssignmentService.transition(published_order.pk,assignment.pk,owner,"cancel","Cancelled")
    with pytest.raises(IntegrityError), transaction.atomic():
        WorkerAssignment.objects.filter(pk=assignment.pk).update(status="ASSIGNED",cancelled_at=None)
    with pytest.raises(IntegrityError), transaction.atomic():
        WorkerAssignment.objects.create(order=published_order,worker=unverified_worker[1])
    with pytest.raises(IntegrityError), transaction.atomic():
        type(published_order).objects.filter(pk=published_order.pk).update(status="COMPLETED")
        with connection.cursor() as cursor: cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_repeated_migration_is_noop_and_row_ids_unchanged(employer_pair,unverified_worker,published_order):
    from django.core.management import call_command
    from django.db.migrations.executor import MigrationExecutor
    _,employer=employer_pair
    assignment=hire(published_order,employer,unverified_worker[1])
    before=list(WorkerAssignment.objects.values())
    call_command("migrate",interactive=False,verbosity=0)
    assert list(WorkerAssignment.objects.values())==before
    assert assignment.history.count()==1
    executor=MigrationExecutor(connection)
    assert executor.migration_plan(executor.loader.graph.leaf_nodes())==[]


def test_assignment_transition_really_waits_for_parent_row_lock(employer_pair,unverified_worker,published_order):
    owner,employer=employer_pair
    assignment=hire(published_order,employer,unverified_worker[1])
    started=Event(); pid=[]
    def start():
        connections.close_all()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                pid.append(cursor.fetchone()[0])
            started.set()
            AssignmentService.transition(published_order.pk,assignment.pk,owner,"start")
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            type(published_order).objects.select_for_update().get(pk=published_order.pk)
            pending=pool.submit(start)
            assert started.wait(5)
            deadline=time.monotonic()+5
            blocked=False
            while time.monotonic()<deadline:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT cardinality(pg_blocking_pids(%s))>0",[pid[0]])
                    blocked=cursor.fetchone()[0]
                if blocked: break
                time.sleep(0.02)
            assert blocked, "Assignment transition never waited for its parent order lock"
        pending.result(timeout=20)
    assignment.refresh_from_db()
    assert assignment.status=="IN_PROGRESS"
