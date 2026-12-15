"""The default retention of a workspace (spec S 9.1, Besluit B1): `retention_years`, null for
every workspace that exists (nothing changes by itself, Besluit B3). A new workspace gets the
kind's value in `services._new_workspace`. Additive."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("workspaces", "0010_unread_and_lingering"),
    ]

    operations = [
        migrations.AddField(
            model_name="workspace",
            name="retention_years",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
    ]
