from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0002_accounts_user_privilege_guard")]

    operations = [
        migrations.AddField(
            model_name="accountdeletionaudit",
            name="erased_media_keys",
            field=models.JSONField(default=list, editable=False),
        ),
    ]
