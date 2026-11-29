"""Render PostgreSQL DDL with Django's installed backend, with connections forbidden.

This is static generation, not PostgreSQL parsing or execution.
"""
from copy import deepcopy
from django.db import connection, connections
from unittest.mock import patch
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.backends.postgresql.psycopg_any import sql as pg_sql
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.operations.special import RunPython


def test_postgres_assignment_ddl_renders_without_connection():
    loader = MigrationLoader(None)
    state = loader.project_state([("orders", "0005_adopt_team_membership")])
    config = deepcopy(connection.settings_dict)
    config.update(ENGINE="django.db.backends.postgresql", NAME="offline_ddl_only", OPTIONS={})
    pg = DatabaseWrapper(config, alias="phase1_offline")
    pg.pg_version = 180006
    def forbidden(*args, **kwargs):
        raise AssertionError("Offline DDL rendering attempted database access")
    pg.ensure_connection = forbidden
    pg.cursor = forbidden
    # Only client-side literal quoting is needed in collect_sql mode; never create a cursor.
    pg.ops.compose_sql = lambda statement, params: statement % tuple(pg_sql.quote(value, None) for value in params) if params else statement
    names = ["0006_assignmentevent_workerassignment_cancellation_reason_and_more",
             "0007_assignment_backfill_and_integrity", "0008_workerassignment_assignment_required_times"]
    with patch.object(connections._connections, pg.alias, pg, create=True), pg.schema_editor(collect_sql=True, atomic=False) as editor:
        for name in names:
            migration = loader.get_migration("orders", name)
            for operation in migration.operations:
                before = state.clone()
                operation.state_forwards("orders", state)
                if not isinstance(operation, RunPython):
                    operation.database_forwards("orders", editor, before, state)
        from importlib import import_module
        editor.execute(import_module("apps.orders.migrations.0007_assignment_backfill_and_integrity").SQL, params=None)
    ddl = "\n".join(editor.collected_sql)
    assert 'ALTER TABLE "orders_service_order_assigned_workers" ADD COLUMN "status" varchar(20)' in ddl
    assert 'CREATE TABLE "orders_assignmentevent"' in ddl
    assert 'CREATE OR REPLACE FUNCTION ishchi_check_hiring' in ddl
    assert 'CREATE TRIGGER ishchi_assignment_write_guard' in ddl
    assert 'DROP TABLE' not in ddl
