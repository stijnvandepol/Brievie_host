"""A server admin needs a second factor (security audit finding 2): since when an account
is a server admin, and the moment the server first ran with the rule."""

import uuid

from django.db import migrations, models
from django.db.migrations.state import StateApps
from django.utils import timezone


def record_rule_start(apps: StateApps, schema_editor: object) -> None:
    """Note when the rule started on this server: an admin of before has 14 days from here.
    Keeps an earlier row, so it is safe to run twice."""
    start_model = apps.get_model("accounts", "AdminFactorRuleStart")
    if not start_model.objects.exists():
        start_model.objects.create(started_at=timezone.now())


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0018_second_factor_last_failure"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="server_admin_since",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="AdminFactorRuleStart",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("started_at", models.DateTimeField()),
                ("singleton", models.BooleanField(default=True, editable=False)),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("singleton",), name="accounts_adminfactorrulestart_singleton"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("singleton", True)),
                        name="accounts_adminfactorrulestart_singleton_true",
                    ),
                ],
            },
        ),
        migrations.RunPython(record_rule_start, migrations.RunPython.noop),
    ]
