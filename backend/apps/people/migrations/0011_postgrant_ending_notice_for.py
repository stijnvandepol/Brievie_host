"""The ending notice of "toegang tot je post" (plan Task 16): `PostGrant.ending_notice_for`,
the end date the notice three days before was sent for. Nullable, so a raw INSERT that
leaves it out keeps working; the table's RLS is unchanged."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("people", "0010_postgrant_preset"),
    ]

    operations = [
        migrations.AddField(
            model_name="postgrant",
            name="ending_notice_for",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
