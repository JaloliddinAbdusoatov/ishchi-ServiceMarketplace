from django.conf import settings
from django.core.management.base import CommandError
from django.core.management.commands.migrate import Command as DjangoMigrate


class Command(DjangoMigrate):
    def execute(self, *args, **options):
        if getattr(settings, "IS_PRODUCTION", False):
            from django.db import connections
            from apps.common.db_authorization import authorize
            if (getattr(settings, "PRODUCTION_PURPOSE", "") != "migration"
                    or options.get("database") != "default" or options.get("app_label")
                    or any(options.get(k) for k in ("fake", "fake_initial", "run_syncdb", "prune"))):
                raise CommandError("Production migrations require the separately approved full forward release.")
            connection = connections["default"]
            authorize(connection.get_connection_params(), "migrate")
            # PostgreSQL releases this session lock on disconnect, including a failed operator run.
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_try_advisory_lock(47811, 1)")
                if not cursor.fetchone()[0]:
                    raise CommandError("Another production migration operator holds the release lock.")
            try:
                return super().execute(*args, **options)
            finally:
                connection.close()
        if getattr(settings, "LOCAL_TARGET_KIND", "") == "work":
            raise CommandError("Runtime migrations are prohibited; select the separately approved local migration operator.")
        if getattr(settings, "LOCAL_TARGET_KIND", "") == "migration":
            from django.db import connections
            from apps.common.db_authorization import authorize
            authorize(connections[options.get("database", "default")].get_connection_params(), "local_migrate")
        return super().execute(*args, **options)
