"""Adopt the existing join table without recreating it or changing membership IDs."""
from django.db import migrations, models
import django.db.models.deletion


def preflight(apps, schema_editor):
    Order = apps.get_model("orders", "ServiceOrder")
    alias = schema_editor.connection.alias
    for order in Order.objects.using(alias).order_by("pk").iterator():
        workers = set(order.assigned_workers.using(alias).values_list("pk", flat=True))
        if order.assigned_worker_id:
            workers.add(order.assigned_worker_id)
        if len(workers) > order.capacity:
            raise RuntimeError("Legacy team exceeds capacity; migration stopped before adoption. Review without deleting history.")
        if order.status == "COMPLETED" and not workers:
            raise RuntimeError("Completed legacy order has no membership evidence; review before migration.")


class Migration(migrations.Migration):
    dependencies = [("orders", "0004_postgres_hiring_integrity")]
    operations = [migrations.RunPython(preflight, migrations.RunPython.noop), migrations.SeparateDatabaseAndState(state_operations=[
        migrations.CreateModel(
            name="WorkerAssignment",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("order", models.ForeignKey(to="orders.serviceorder", related_name="assignments", db_column="serviceorder_id", on_delete=django.db.models.deletion.PROTECT)),
                ("worker", models.ForeignKey(to="profiles.workerprofile", related_name="assignments", db_column="workerprofile_id", on_delete=django.db.models.deletion.PROTECT)),
            ],
            options={"db_table": "orders_service_order_assigned_workers", "ordering": ["id"], "unique_together": {("order", "worker")}},
        ),
        migrations.AlterField(model_name="serviceorder", name="assigned_workers",
            field=models.ManyToManyField(blank=True, related_name="team_orders", to="profiles.workerprofile", through="orders.WorkerAssignment")),
    ])]
